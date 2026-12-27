// Generates fictional QA cards on macOS. Supply a fresh private directory.
import CoreGraphics
import CoreText
import Foundation
import ImageIO
import UniformTypeIdentifiers

guard CommandLine.arguments.count == 2 else { exit(2) }
let folder=URL(fileURLWithPath:CommandLine.arguments[1],isDirectory:true)
try FileManager.default.createDirectory(at:folder,withIntermediateDirectories:false,attributes:[.posixPermissions:0o700])
let labels = ["提交订单 ¥123.45", "已售罄", "单独购买 ¥123  拼单 ¥100",
              "提交订单 ¥123.45", "提交订单 ¥123.45 ¥145.67", "已售罄 ¥123.45"]
for (i,text) in labels.enumerated() {
    let context=CGContext(data:nil,width:924,height:1000,bitsPerComponent:8,bytesPerRow:924*4,
        space:CGColorSpaceCreateDeviceRGB(),bitmapInfo:CGImageAlphaInfo.noneSkipLast.rawValue)!
    context.setFillColor(CGColor(gray:1,alpha:1))
    context.fill(CGRect(x:0,y:0,width:924,height:1000))
    // Simulate a bottom inset for the last three cards.
    if i >= 3 { context.translateBy(x:0,y:22) }
    context.setFillColor(CGColor(red:0.9,green:0.12,blue:0.12,alpha:1))
    context.fill(CGRect(x:20,y:14,width:884,height:92))
    let attrs = [kCTFontAttributeName:CTFontCreateWithName("PingFangSC-Medium" as CFString,39,nil),
                 kCTForegroundColorAttributeName:CGColor(gray:1,alpha:1)] as CFDictionary
    let title = CTLineCreateWithAttributedString(CFAttributedStringCreate(nil,text as CFString,attrs))
    context.textPosition=CGPoint(x:(924-CTLineGetTypographicBounds(title,nil,nil,nil))/2,y:49)
    CTLineDraw(title,context)
    let path = folder.appendingPathComponent("fiction-\(i).png")
    let file = CGImageDestinationCreateWithURL(path as CFURL,UTType.png.identifier as CFString,1,nil)!
    CGImageDestinationAddImage(file,context.makeImage()!,nil)
    guard CGImageDestinationFinalize(file) else {exit(1)}
    print(path.path)
}
