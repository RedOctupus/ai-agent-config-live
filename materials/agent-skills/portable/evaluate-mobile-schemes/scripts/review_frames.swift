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
                frames.append(["name": file, "requested_s": t, "at_s": actual.seconds])
            } catch {
                missed.append(t)
            }
        }
        guard !frames.isEmpty else { throw FrameFailure.noFrames }
        let doc: [String: Any] = ["duration": duration, "frames": frames, "missed": missed]
        FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: doc))
    }
}
