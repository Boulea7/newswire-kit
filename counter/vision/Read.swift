import Foundation
import ImageIO
import Vision

// Private pipe protocol. Never pass a file path or a URL to ImageIO.
struct Frame: Decodable {
    let image: Data
    let regions: [String: [Double]]
}
struct Result: Encodable {
    let width: Int
    let height: Int
    let texts: [String: String]
}
enum Invalid: Error { case image, region }

func readFrame(_ frame: Frame) throws -> Result {
    guard let source = CGImageSourceCreateWithData(frame.image as CFData, nil),
          CGImageSourceGetCount(source) == 1,
          let info = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
          (info[kCGImagePropertyOrientation] as? Int ?? 1) == 1,
          let width = info[kCGImagePropertyPixelWidth] as? Int,
          let height = info[kCGImagePropertyPixelHeight] as? Int,
          (1...8192).contains(width), (1...8192).contains(height),
          width * height <= 20000000,
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
    else { throw Invalid.image }

    var texts = [String: String]()
    for name in ["selection", "stock", "top", "button"] {
        try autoreleasepool {
            guard let box = frame.regions[name], box.count == 4 else { throw Invalid.region }
            // Round inwards to avoid including even one pixel outside the box.
            let x = ceil(box[0] * Double(width)), y = ceil(box[1] * Double(height))
            let w = floor((box[0] + box[2]) * Double(width)) - x
            let h = floor((box[1] + box[3]) * Double(height)) - y
            guard x >= 0, y >= 0, w >= 12, h >= 12, x+w <= Double(width), y+h <= Double(height),
                  let crop = image.cropping(to: CGRect(x: x, y: y, width: w, height: h))
            else { throw Invalid.region }
            let request = VNRecognizeTextRequest()
            request.recognitionLevel = .accurate
            request.recognitionLanguages = ["zh-Hans", "en-US"]
            request.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: crop, options: [:]).perform([request])
            guard let observations = request.results, observations.count == 1 else { return }
            let options = observations[0].topCandidates(2)
            guard let best = options.first, best.confidence >= 0.90,
                  options.count == 1 || best.confidence - options[1].confidence >= 0.10
            else { return }
            texts[name] = best.string
        }
    }
    return Result(width: width, height: height, texts: texts)
}

while let line = readLine() {
    autoreleasepool {
        do {
            let input = try JSONDecoder().decode(Frame.self, from: Data(line.utf8))
            let output = try JSONEncoder().encode(readFrame(input))
            FileHandle.standardOutput.write(output + Data([10]))
        } catch {
            FileHandle.standardOutput.write(Data("null\n".utf8))
        }
    }
}
