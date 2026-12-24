// Internal helper for review_capture.py. The caller binds a DevEco PID to the active run.
// Never ask for permission, capture a display, enable audio or switch to another window.
import Foundation
import ScreenCaptureKit
import AVFoundation
import CoreGraphics
import AppKit

struct Failure: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

@available(macOS 15.0, *)
final class Recorder: NSObject, SCRecordingOutputDelegate, SCStreamDelegate {
    private let lock = NSLock()
    private var live = false
    private var done = false
    private var failure: Error?
    func recordingOutputDidStartRecording(_ recordingOutput: SCRecordingOutput) {
        lock.withLock { live = true }
    }
    func recordingOutputDidFinishRecording(_ recordingOutput: SCRecordingOutput) {
        lock.withLock { done = true }
    }
    func recordingOutput(_ recordingOutput: SCRecordingOutput, didFailWithError error: Error) {
        lock.withLock { failure = error }
    }
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        lock.withLock { failure = error }
    }
    func check(finishing: Bool = false) throws -> Bool {
        try lock.withLock {
            if let failure { throw failure }
            if done && !finishing { throw Failure("录制意外结束") }
            return finishing ? done : live
        }
    }
    func wait(finishing: Bool = false) async throws {
        for _ in 0..<120 {
            if try check(finishing: finishing) { return }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        throw Failure(finishing ? "等待视频封装超时" : "未收到开始录制回执")
    }
}

@main
struct SingleWindow {
    static func emit(_ fields: [String: Any]) throws {
        var json = try JSONSerialization.data(withJSONObject: fields)
        json.append(10)
        FileHandle.standardOutput.write(json)
    }
    @MainActor
    static func main() async {
        do {
            guard #available(macOS 15.0, *) else { throw Failure("单窗口输出需要 macOS 15 或更新版本") }
            guard CGPreflightScreenCaptureAccess() else {
                throw Failure("当前调用方未获得 macOS 屏幕录制权限，未请求授权。可检查系统设置中的隐私与安全性，或用设备截图")
            }
            if CommandLine.arguments.dropFirst().elementsEqual(["--check"]) {
                try emit(["permission": true])
                return
            }
            // Initialize the WindowServer connection before constructing a desktop-independent filter.
            _ = NSApplication.shared.setActivationPolicy(.prohibited)
            try await record()
        } catch {
            FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
            exit(1)
        }
    }

    @available(macOS 15.0, *)
    static func record() async throws {
        let args = CommandLine.arguments
        guard args.count == 5, let pid = Int32(args[1]), pid > 0,
              let windowID = UInt32(args[2]), let seconds = Int(args[3]), (1...180).contains(seconds)
        else { throw Failure("窗口参数无效") }
        let file = URL(fileURLWithPath: args[4])
        guard !FileManager.default.fileExists(atPath: file.path) else { throw Failure("视频路径已存在") }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        let candidates = content.windows.filter {
            $0.owningApplication?.processID == pid && $0.isOnScreen && $0.windowLayer == 0 &&
            $0.frame.width >= 180 && $0.frame.height >= 180
        }
        let matches = candidates.filter { windowID == 0 || windowID == $0.windowID }
        guard matches.count == 1, let window = matches.first else {
            let options = candidates.map { "\($0.windowID) (\(Int($0.frame.width))×\(Int($0.frame.height)))" }
            throw Failure(options.isEmpty ? "指定进程没有可见模拟器窗口" :
                "未唯一匹配模拟器窗口。核实后用 --window-id 指定同进程窗口 \(options.joined(separator: ", "))")
        }
        let filter = SCContentFilter(desktopIndependentWindow: window)
        let config = SCStreamConfiguration()
        let scale = min(CGFloat(filter.pointPixelScale), 2160 / max(window.frame.width, window.frame.height))
        config.width = Int(window.frame.width * scale / 2) * 2
        config.height = Int(window.frame.height * scale / 2) * 2
        config.minimumFrameInterval = CMTime(value: 1, timescale: 60)
        config.showsCursor = false
        config.includeChildWindows = false
        config.capturesAudio = false
        config.captureMicrophone = false
        config.ignoreShadowsSingleWindow = true
        let recorder = Recorder()
        let stream = SCStream(filter: filter, configuration: config, delegate: recorder)
        let settings = SCRecordingOutputConfiguration()
        settings.outputURL = file
        settings.outputFileType = .mp4
        settings.videoCodecType = .h264
        let output = SCRecordingOutput(configuration: settings, delegate: recorder)
        try stream.addRecordingOutput(output)
        try await stream.startCapture()
        try await recorder.wait()
        try emit(["ready": true, "window_id": window.windowID, "pid": pid,
                  "width": config.width, "height": config.height, "started": Date().timeIntervalSince1970])
        let end = ProcessInfo.processInfo.systemUptime + Double(seconds)
        while ProcessInfo.processInfo.systemUptime < end {
            _ = try recorder.check()
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        try await stream.stopCapture()
        try await recorder.wait(finishing: true)
        let asset = AVURLAsset(url: file)
        let tracks = try await asset.loadTracks(withMediaType: .video)
        let duration = try await asset.load(.duration).seconds
        guard let track = tracks.first, duration.isFinite, duration > 0,
              try await asset.loadTracks(withMediaType: .audio).isEmpty else {
            throw Failure("未取得有效的无声视频轨道")
        }
        let image = try await AVAssetImageGenerator(asset: asset).image(at: .zero).image
        let fps = try await track.load(.nominalFrameRate)
        try emit(["duration": duration, "nominal_fps": fps, "decoded_width": image.width,
                  "decoded_height": image.height, "audio": false])
    }
}
