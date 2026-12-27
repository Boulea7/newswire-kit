import Foundation
import CryptoKit
import Vision
import CoreGraphics
import ImageIO

// A tray, not a full screen. Raw OCR, the filename, the path and the pixels
// never enter the JSON output. Same-image variants are correlated observations.
struct Token: Encodable {
    let labels: [String]
    let prices: [String]
    let confidence: Int
    let box: [Int]
}
struct Scan: Encodable {
    let line: Int
    let image: String
    let width: Int
    let strike: [Int]
    let offset: Int
    let retry: [Token]?
    let redPercent: Int
    let passes: [[Token]]
    let error: String?
}
enum Failure: Error { case invalid, geometry, scale }
let labels = ["会员", "拼团", "成团", "人团", "人拼", "拼购", "拼价", "团长", "拼着买", "专属", "满减", "限时", "团购", "团价", "参团", "直播", "专享", "新客", "新人", "首单", "粉丝", "补贴", "券后", "提交订单", "确认订单", "去支付", "确认支付", "立即支付", "立即购买", "立即拼单", "单独购买", "发起拼单", "参与拼单", "拼单", "单买", "原价", "单价", "定金", "分期", "每月", "预售", "售罄", "抢光", "售完", "缺货", "无货", "补货", "到货通知", "不可选", "选择规格", "请选择", "暂不可", "已下架", "库存不足", "不可购买", "月供", "已售", "到手", "提交", "优惠", "付款", "确定", "确认", "开团", "已选", "件", "支付"]
let number = try! NSRegularExpression(pattern: #"[¥￥Y丫羊]?[0-9][0-9.,，。]*"#)
func token(_ observation: VNRecognizedTextObservation, w: Int, h: Int) -> Token? {
    guard let candidate = observation.topCandidates(1).first else {return nil}
    let text = candidate.string.replacingOccurrences(of:" ", with:"")
    let tags = labels.filter { text.contains($0) }
    let ns = text as NSString
    let values = number.matches(in:text,range:NSRange(location:0,length:ns.length)).compactMap { m -> String? in
        let v = ns.substring(with:m.range)
        return v.count <= 9 ? v : nil
    }
    if tags.isEmpty && values.isEmpty {return nil}
    let r = observation.boundingBox
    return Token(labels:tags, prices:values, confidence:Int(candidate.confidence*100),
                 box:[Int(r.minX*CGFloat(w)),Int((1-r.maxY)*CGFloat(h)),
                      Int(r.maxX*CGFloat(w)),Int((1-r.minY)*CGFloat(h))])
}

func read(_ image: CGImage, w:Int, h:Int, languages:[String]) throws -> [Token] {
    let request=VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.recognitionLanguages = languages
    request.preferBackgroundProcessing = true
    try VNImageRequestHandler(cgImage:image,options:[:]).perform([request])
    return (request.results ?? []).compactMap{token($0,w:w,h:h)}
}

func findStrike(_ data: UnsafePointer<UInt8>, w:Int, h:Int) -> [Int] {
    func white(_ x:Int,_ y:Int) -> Bool {data[4*(y*w+x)] < 130}
    var left=0, right=0, row=0
    for y in h/4..<(h*2/3) {
        var x=w/8
        while x < w*7/8 {
            if !white(x,y) {x+=1;continue}
            let l=x
            while x < w*7/8 && white(x,y) {x+=1}
            if x-l > right-left {left=l;right=x;row=y}
        }
    }
    guard right-left > w/16 else {return []}
    var both=0
    let v=h/14
    for x in left..<right {
        if (row-2*v...row-v).contains(where:{white(x,$0)}) &&
           (row+v...row+2*v).contains(where:{white(x,$0)}) { both+=1 }
    }
    return [left, right, row, 100*both/(right-left)]
}

// Find the bottom-connected red action band. Device frames can include a
// separate home-indicator margin. Do not scale the search by screenshot height.
func bottomOffset(_ image: CGImage, w: Int, h: Int) throws -> Int {
    let span = min(image.height, h + h/2)
    guard let block = image.cropping(to:CGRect(x:0,y:image.height-span,width:w,height:span)),
          let rgb = CGContext(data:nil,width:w,height:span,bitsPerComponent:8,bytesPerRow:w*4,
                              space:CGColorSpaceCreateDeviceRGB(),bitmapInfo:CGImageAlphaInfo.noneSkipLast.rawValue),
          let bytes=rgb.data?.assumingMemoryBound(to:UInt8.self) else {throw Failure.geometry}
    rgb.draw(block,in:CGRect(x:0,y:0,width:w,height:span))
    var rows = [Int]()
    for y in 0..<span {
        var n=0
        for x in stride(from:0,to:w,by:4) {
            let i=(y*w+x)*4
            let r=Int(bytes[i])
            if r>135 && r>Int(bytes[i+1])+70 && r>Int(bytes[i+2])+50 {n+=1}
        }
        if n*8 > w {rows.append(y)}
    }
    guard let last = rows.last, let first = rows.first,
          last-first >= h*2/3, last-first <= h*6/5, rows.count >= h/2 else {return 0}
    let margin = span - last
    guard margin > h/5, margin < h/2 else {return 0}
    return max(0,margin-h/9)
}

func scan(_ path:String, line:Int) throws -> Scan {
    guard path.hasPrefix("/"), path.hasSuffix(".jpg") || path.hasSuffix(".png") || path.hasSuffix(".jpeg")
        else {throw Failure.invalid}
    let url = URL(fileURLWithPath:path)
    let attrs = try url.resourceValues(forKeys:[.isRegularFileKey,.isSymbolicLinkKey,.fileSizeKey])
    guard attrs.isRegularFile == true, attrs.isSymbolicLink != true,
          let bytes = attrs.fileSize, bytes < 32*1024*1024,
          let bytesIn = try? Data(contentsOf:url),
          let file = CGImageSourceCreateWithData(bytesIn as CFData,nil),
          CGImageSourceGetCount(file)==1,
          let props = CGImageSourceCopyPropertiesAtIndex(file,0,nil) as? [CFString:Any],
          let w = props[kCGImagePropertyPixelWidth] as? Int,
          let height = props[kCGImagePropertyPixelHeight] as? Int,
          (460...4000).contains(w), (400...6000).contains(height),
          (props[kCGImagePropertyOrientation] as? Int ?? 1)==1,
          let source = CGImageSourceCreateImageAtIndex(file,0,nil) else {throw Failure.invalid}
    let h = Int((Double(w)*120/924).rounded())
    let offset = try bottomOffset(source,w:w,h:h)
    let bottom = CGRect(x:0,y:height-h-offset,width:w,height:h)
    guard let tray = source.cropping(to:bottom),
          let rgb = CGContext(data:nil,width:w,height:h,bitsPerComponent:8,bytesPerRow:w*4,
              space:CGColorSpaceCreateDeviceRGB(),bitmapInfo:CGImageAlphaInfo.noneSkipLast.rawValue),
          let data=rgb.data?.assumingMemoryBound(to:UInt8.self) else {throw Failure.geometry}
    rgb.draw(tray,in:CGRect(x:0,y:0,width:w,height:h))
    var red=0
    for i in 0..<(w*h) {
        let x=4*i, r=Int(data[x]), g=Int(data[x+1]), b=Int(data[x+2])
        if r>135 && r>g+70 && r>b+50 {red+=1}
        let gray=UInt8(255-min(g,b))
        data[x]=gray;data[x+1]=gray;data[x+2]=gray
    }
    // A crossed-out list price has a long, bright horizontal through the
    // middle of the figures. Check for strokes both above and below the line.
    let strike = findStrike(data,w:w,h:h)
    let s=2, cw=Int(Double(w)*0.78), inset=(w-cw)/2
    guard let mono=rgb.makeImage(),
          let zoom=CGContext(data:nil,width:cw*s,height:h*s,bitsPerComponent:8,bytesPerRow:cw*s*4,
                       space:CGColorSpaceCreateDeviceRGB(),bitmapInfo:CGImageAlphaInfo.noneSkipLast.rawValue)
          else {throw Failure.scale}
    zoom.interpolationQuality = .high
    zoom.draw(mono,in:CGRect(x:-inset*s,y:0,width:w*s,height:h*s))
    guard let large=zoom.makeImage() else {throw Failure.scale}
    let zh=["zh-Hans","en-US"]
    let a = try read(tray,w:w,h:h,languages:zh)
    let b = try read(large,w:cw,h:h,languages:zh)
    // Omit the crossed-out figure, if present, from the numeric cross-check.
    let end = strike.isEmpty ? w-inset : strike[0]-w/180
    let start = max(inset, end-w*4/9)
    let area = CGRect(x:(start-inset)*s,y:0,width:(end-start)*s,height:h*s)
    guard let cut=large.cropping(to:area) else {throw Failure.scale}
    var c = try read(cut,w:end-start,h:h,languages:["en-US"])
    if c.isEmpty { c = try read(large,w:cw,h:h,languages:["en-US"]) }
    // A clipped amount in a neighbouring row can confuse the original-color
    // OCR. If a pass did not find a marked price, re-read just the button.
    let missing = [a,b].contains { boxes in
        !boxes.flatMap(\.prices).contains { $0.hasPrefix("¥") || $0.hasPrefix("￥") }
    }
    var retry:[Token]?
    if missing && red*100 >= 55*w*h {
        let crop = CGRect(x:0,y:h/8,width:w,height:h*3/4)
        guard let tight=mono.cropping(to:crop) else {throw Failure.scale}
        retry = try read(tight,w:w,h:h*3/4,languages:zh)
    }
    let hash=SHA256.hash(data:bytesIn).map {String(format:"%02x",$0)}.joined()
    return Scan(line:line,image:hash,width:w,strike:strike,offset:offset,retry:retry,redPercent:100*red/(w*h),passes:[a,b,c],error:nil)
}

Thread.current.qualityOfService = .background
var line=0
while let path=readLine(){
    line+=1
    autoreleasepool {
        let value:Scan
        do{value=try scan(path,line:line)}
        catch{value=Scan(line:line,image:"",width:0,strike:[],offset:0,retry:nil,redPercent:0,passes:[],error:"local_image_or_ocr_failed")}
        if let data=try? JSONEncoder().encode(value){
            FileHandle.standardOutput.write(data+Data([10]))
        }
    }
}
