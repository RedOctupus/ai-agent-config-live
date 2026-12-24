// Independent test oracle. Decode every sample in presentation order, with no thumbnails.
import AVFoundation
import CoreVideo
import Foundation

enum TestFailure: Error { case empty, badFrame }

struct Inspect {
    static func examine(_ sample: CMSampleBuffer) throws -> [String:Any] {
        guard let image = CMSampleBufferGetImageBuffer(sample),
              CVPixelBufferLockBaseAddress(image, .readOnly) == kCVReturnSuccess else { throw TestFailure.badFrame }
        defer { CVPixelBufferUnlockBaseAddress(image, .readOnly) }
        guard let raw = CVPixelBufferGetBaseAddress(image) else { throw TestFailure.badFrame }
        let width = CVPixelBufferGetWidth(image), height = CVPixelBufferGetHeight(image)
        let stride = CVPixelBufferGetBytesPerRow(image)
        var a=0, b=0, other=0, run=0, center = -1.0, button=0, ySum=0
        for y in 0..<height {
            let row = raw.advanced(by: y*stride).assumingMemoryBound(to: UInt8.self)
            var streak = 0
            for x in 0..<width {
                let blue=row[4*x], green=row[4*x+1], red=row[4*x+2]
                if red < 49 && green > 48 && green < 149 && blue > 172 {
                    button += 1
                    ySum += y
                }
                if red < 60 && green < 103 && blue > 122 { a += 1 }
                if red < 60 && green >= 104 && blue < 125 { b += 1 }
                if red > 126 && green < 54 && blue > 43 && blue < 116 { other += 1 }
                if y > height/4 && y < height*3/4 && red > 235 && green > 235 && blue > 235 {
                    streak += 1
                    if streak > width/4 && streak > run {
                        run = streak
                        center = (Double(x) - 0.5 * Double(run-1)) / Double(width)
                    }
                } else { streak = 0 }
            }
        }
        let n=Double(width*height)
        return ["seconds":CMSampleBufferGetPresentationTimeStamp(sample).seconds,
                "a":Double(a)/n, "b":Double(b)/n, "foreign":other, "marker":center,
                "buttonY":Double(button)/n > 0.003 ? Double(ySum)/Double(button*height) : -1.0]
    }

    static func main() async throws {
        let asset = AVURLAsset(url: URL(fileURLWithPath: CommandLine.arguments[1]))
        let videos = try await asset.loadTracks(withMediaType: .video)
        let audios = try await asset.loadTracks(withMediaType: .audio)
        guard let video = videos.first else { throw TestFailure.empty }
        let reader = try AVAssetReader(asset: asset)
        let output = AVAssetReaderTrackOutput(track:video, outputSettings:[
            kCVPixelBufferPixelFormatTypeKey as String:kCVPixelFormatType_32BGRA])
        reader.add(output)
        guard reader.startReading() else { throw TestFailure.empty }
        var rows = [[String:Any]]()
        while let sample = output.copyNextSampleBuffer() {
            rows.append(try autoreleasepool { try examine(sample) })
        }
        let result:[String:Any] = ["audio":audios.count,"videos":videos.count,
                                   "complete":reader.status == .completed,"frames":rows]
        FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject:result))
    }
}

try await Inspect.main()
