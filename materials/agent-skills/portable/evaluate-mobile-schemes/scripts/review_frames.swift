// Local review thumbnails. Never request a display, audio, permissions, or a device.
import Foundation
import AVFoundation
import AppKit

enum FrameFailure: Error { case invalidMovie, invalidRequest, noFrames }

@main struct ReviewFrames {
    static func main() async throws {
        let args = CommandLine.arguments
        guard args.count >= 4, args.count <= 27 else { throw FrameFailure.invalidRequest }
        let input = URL(fileURLWithPath: args[1])
        let output = URL(fileURLWithPath: args[2], isDirectory: true)
        let asset = AVURLAsset(url: input)
        let duration = try await asset.load(.duration).seconds
        let tracks = try await asset.loadTracks(withMediaType: .video)
        guard duration.isFinite, duration > 0, !tracks.isEmpty else { throw FrameFailure.invalidMovie }
        let reader = AVAssetImageGenerator(asset: asset)
        reader.maximumSize = CGSize(width: 900, height: 1200)
        reader.appliesPreferredTrackTransform = true
        reader.requestedTimeToleranceBefore = CMTime(seconds: 0.15, preferredTimescale: 600)
        reader.requestedTimeToleranceAfter = reader.requestedTimeToleranceBefore
        var frames = [[String: Any]]()
        var missed = [Double]()
        let overview = ProcessInfo.processInfo.environment["MOBILE_REVIEW_OVERVIEW"] == "1"
        var images = [(CGImage, Double)]()
        for (i, arg) in args.dropFirst(3).enumerated() {
            guard let value = Double(arg.dropFirst()), value.isFinite, value >= 0 else {
                throw FrameFailure.invalidRequest
            }
            let t = arg.hasPrefix("f") ? value * duration : value
            guard t < duration else { missed.append(t); continue }
            let requested = CMTime(seconds: t, preferredTimescale: 600)
            do {
                let (image, actual) = try await reader.image(at: requested)
                guard actual.seconds.isFinite,
                      let data = NSBitmapImageRep(cgImage: image).representation(using: .jpeg,
                                properties: [.compressionFactor: 0.88]) else {
                    missed.append(t); continue
                }
                let file = "frame-\(i).jpg"
                try data.write(to: output.appendingPathComponent(file), options: .atomic)
                if overview && !images.contains(where: { $0.1 == actual.seconds }) {
                    images.append((image, actual.seconds))
                }
                frames.append(["name": file, "requested_s": t, "at_s": actual.seconds])
            } catch {
                missed.append(t)
            }
        }
        guard !frames.isEmpty else { throw FrameFailure.noFrames }
        var doc: [String: Any] = ["duration": duration, "frames": frames, "missed": missed]
        // A bounded contact sheet is a reading aid, never an original or a view receipt.
        if overview, let first = images.first, images.count <= 12 {
            let cellW = min(720, first.0.width)
            let cellH = min(760, max(1, first.0.height * cellW / first.0.width))
            let cols = images.count <= 2 ? 1 : (images.count <= 6 ? 2 : 3)
            let w = cellW * cols, h = (cellH + 26) * ((images.count+cols-1)/cols)
            if let canvas = CGContext(data:nil, width:w, height:h, bitsPerComponent:8,
                                       bytesPerRow:0, space:CGColorSpaceCreateDeviceRGB(),
                                       bitmapInfo:CGImageAlphaInfo.noneSkipLast.rawValue) {
                canvas.setFillColor(CGColor(gray:0.08,alpha:1))
                canvas.fill(CGRect(x:0,y:0,width:w,height:h))
                for (i, entry) in images.enumerated() {
                    let (frame, seconds) = entry
                    let scale = min(Double(cellW)/Double(frame.width),Double(cellH)/Double(frame.height))
                    let x = (i%cols)*cellW, y = h-(i/cols+1)*(cellH+26)
                    canvas.draw(frame,in:CGRect(x:Double(x), y:Double(y+26),
                                  width:scale*Double(frame.width),height:scale*Double(frame.height)))
                    let stamp = String(format:"%.3f s", locale:Locale(identifier:"en_US_POSIX"),seconds)
                    let text = NSAttributedString(string:stamp,attributes:[
                        .font:NSFont.monospacedDigitSystemFont(ofSize:16,weight:.regular),
                        .foregroundColor:NSColor.white])
                    canvas.textPosition = CGPoint(x:x+6,y:y+7)
                    CTLineDraw(CTLineCreateWithAttributedString(text),canvas)
                }
                if let sheet=canvas.makeImage(), let data=NSBitmapImageRep(cgImage:sheet)
                      .representation(using:.jpeg,properties:[.compressionFactor:0.91]) {
                    try data.write(to:output.appendingPathComponent("overview.jpg"),options:.atomic)
                    doc["overview"]=true
                }
            }
        }
        FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: doc))
    }
}
