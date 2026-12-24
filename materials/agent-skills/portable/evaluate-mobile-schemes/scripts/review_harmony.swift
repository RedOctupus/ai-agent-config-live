// Video-only encoder for the authorized OH_AVScreenCapture surface. No display access.
// Every input frame carries the monotonic timestamp of its OS callback. There is
// no timer, interpolation, screenshot importer or synthetic frame in this process.
import Foundation
import AVFoundation
import CoreVideo

enum StreamError: Error { case badInput, badTime, noEncoder, noFrame, undecodable }

struct WindowStream {
    static let width = 628, height = 1380
    static let input = FileHandle.standardInput
    static let replies = FileHandle.standardOutput

    static func read(_ count: Int) throws -> Data {
        var bytes = Data()
        while bytes.count < count {
            guard let part = try input.read(upToCount:count-bytes.count), !part.isEmpty else { break }
            bytes.append(part)
        }
        return bytes
    }

    static func push(_ source: Data, _ time: CMTime, _ adapter: AVAssetWriterInputPixelBufferAdaptor) throws {
        guard let pool = adapter.pixelBufferPool, source.count == width*height*4 else { throw StreamError.badInput }
        var next: CVPixelBuffer?
        guard CVPixelBufferPoolCreatePixelBuffer(nil,pool,&next) == kCVReturnSuccess, let buffer = next,
              CVPixelBufferLockBaseAddress(buffer, []) == kCVReturnSuccess else { throw StreamError.noFrame }
        let stride = CVPixelBufferGetBytesPerRow(buffer)
        if let address = CVPixelBufferGetBaseAddress(buffer) {
            source.withUnsafeBytes { raw in
                let src = raw.bindMemory(to: UInt32.self)
                for y in 0..<height {
                    let dest = address.advanced(by: y*stride).assumingMemoryBound(to: UInt32.self)
                    let start = y * width
                    for x in 0..<width {
                        let pixel = src[start+x]
                        dest[x] = pixel & 0xff00ff00 | (pixel & 0xff) << 16 | (pixel >> 16) & 0xff
                    }
                }
            }
        } else { CVPixelBufferUnlockBaseAddress(buffer, []); throw StreamError.noFrame }
        CVPixelBufferUnlockBaseAddress(buffer, [])
        guard adapter.append(buffer, withPresentationTime:time) else { throw StreamError.noEncoder }
    }

    static func encode(to url:URL) async throws -> Int {
        let writer = try AVAssetWriter(outputURL:url,fileType:.mp4)
        let settings:[String:Any] = [
            AVVideoCodecKey:AVVideoCodecType.h264, AVVideoWidthKey:width, AVVideoHeightKey:height,
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey:4_000_000, AVVideoAllowFrameReorderingKey:false,
                AVVideoMaxKeyFrameIntervalKey:15
            ]
        ]
        let video = AVAssetWriterInput(mediaType:.video,outputSettings:settings)
        video.expectsMediaDataInRealTime = true
        let attrs:[String:Any] = [
            kCVPixelBufferWidthKey as String:width, kCVPixelBufferHeightKey as String:height,
            kCVPixelBufferPixelFormatTypeKey as String:kCVPixelFormatType_32BGRA
        ]
        let adapter = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput:video,sourcePixelBufferAttributes:attrs)
        guard writer.canAdd(video) else { throw StreamError.noEncoder }
        writer.add(video)
        guard writer.startWriting() else { throw StreamError.noEncoder }
        writer.startSession(atSourceTime:.zero)
        try replies.write(contentsOf:Data([82]))
        var count=0, first:Int64=0, last:Int64=0
        while true {
            let header = try read(8)
            if header.isEmpty { break }
            guard header.count==8 else { throw StreamError.badInput }
            let stamp=header.withUnsafeBytes { Int64(littleEndian:$0.loadUnaligned(as:Int64.self)) }
            if count==0 { first=stamp }
            guard stamp>last else { throw StreamError.badTime }
            let rgba = try read(width*height*4)
            let limit = ProcessInfo.processInfo.systemUptime+1
            while !video.isReadyForMoreMediaData {
                guard writer.status == .writing && ProcessInfo.processInfo.systemUptime<limit
                    else { throw StreamError.noEncoder }
                try await Task.sleep(nanoseconds:1_000_000)
            }
            try autoreleasepool { try push(rgba,CMTime(value:stamp-first,timescale:1_000_000),adapter) }
            count += 1
            last=stamp
            try replies.write(contentsOf:Data([43]))
        }
        guard count>0 else { throw StreamError.noFrame }
        video.markAsFinished()
        await writer.finishWriting()
        guard writer.status == .completed else { throw StreamError.noEncoder }
        return count
    }

    static func verify(_ url:URL,_ expected:Int) async throws {
        let asset = AVURLAsset(url:url)
        let tracks = try await asset.loadTracks(withMediaType:.video)
        let audio = try await asset.loadTracks(withMediaType:.audio)
        let duration = try await asset.load(.duration).seconds
        guard tracks.count==1 && audio.isEmpty && duration.isFinite && duration>0 else { throw StreamError.undecodable }
        let reader=try AVAssetReader(asset:asset)
        let video=AVAssetReaderTrackOutput(track:tracks[0],outputSettings:[
            kCVPixelBufferPixelFormatTypeKey as String:kCVPixelFormatType_32BGRA])
        reader.add(video)
        guard reader.startReading() else { throw StreamError.undecodable }
        var count=0, last = -1.0, gap=0.0
        while let sample=video.copyNextSampleBuffer() {
            let time=CMSampleBufferGetPresentationTimeStamp(sample).seconds
            guard CMSampleBufferGetImageBuffer(sample) != nil && time.isFinite && time>=0 && time>last
                else { throw StreamError.undecodable }
            if last>=0 { gap=max(gap,time-last) }
            count += 1
            last=time
        }
        guard reader.status == .completed && count==expected else { throw StreamError.undecodable }
        let receipt:[String:Any]=["frames":count,"audio":false,"duration":duration,"decoded":true,
                                  "lastTime":last,"maxGap":gap]
        try replies.write(contentsOf:JSONSerialization.data(withJSONObject:receipt))
    }

    static func main() async {
        do {
            guard CommandLine.arguments.count==2 else { throw StreamError.badInput }
            let url=URL(fileURLWithPath:CommandLine.arguments[1])
            let frames=try await encode(to:url)
            try await verify(url,frames)
        } catch {
            FileHandle.standardError.write(Data("\(error)\n".utf8))
            exit(2)
        }
    }
}

await WindowStream.main()
