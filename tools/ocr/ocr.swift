// On-device text recognition (Apple Vision) for sign crops. Built on demand by pipeline/signread/read.py:
//   swiftc -O tools/ocr/ocr.swift -o data/work/bin/ocr
// usage: ocr <image>...  -> one JSON line per image: {"f": path, "t": [[text, confidence, x, y, w, h]]}
import Foundation
import Vision
import AppKit
for path in CommandLine.arguments.dropFirst() {
  guard let img = NSImage(contentsOfFile: path), let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { continue }
  let req = VNRecognizeTextRequest(); req.recognitionLevel = .accurate; req.usesLanguageCorrection = false
  try? VNImageRequestHandler(cgImage: cg).perform([req])
  // boundingBox is normalised with the origin at the bottom left
  let t: [[Any]] = (req.results ?? []).compactMap { o in
    guard let c = o.topCandidates(1).first else { return nil }
    let b = o.boundingBox
    return [c.string, Double(c.confidence), Double(b.minX), Double(1 - b.maxY), Double(b.width), Double(b.height)]
  }
  let d = try! JSONSerialization.data(withJSONObject: ["f": path, "t": t])
  print(String(data: d, encoding: .utf8)!)
}
