// Desktop pet: an always-on-top floating pill that shows how the factory is doing.
// Read-only. It never decides anything; it only lets a human glance at the loop.
//
// Data: reads <ledger>/pet.json (written by tick.py every round) once every 30 seconds.
// Click: expand a panel with the numbers and the decisions waiting on you. Drag: move it.
// Right-click: refresh / open BOARD.md / quit.
//
// Build: swiftc -O Pet.swift -o Pet -framework AppKit -framework WebKit
// Run:   ./Pet /path/to/ledger        (try ./Pet ./demo for the sample data)
import AppKit
import WebKit

let ledgerDir = URL(fileURLWithPath: CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "./ledger")
let pillSize = NSSize(width: 236, height: 52)
let listSize = NSSize(width: 400, height: 520)

struct Counts { var lanes = "…", live = "…", must = 0 }

final class PetView: NSView {
    var counts = Counts() { didSet { needsDisplay = true } }
    var failed = false { didSet { needsDisplay = true } }
    var blink = false { didSet { needsDisplay = true } }
    var hop: CGFloat = 0 { didSet { needsDisplay = true } }
    var onClick: (() -> Void)?
    var onMenu: ((NSEvent) -> Void)?
    private var downAt: NSPoint?
    private var dragged = false

    override func draw(_ dirty: NSRect) {
        NSColor(white: 0.12, alpha: 0.92).setFill()
        NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 26, yRadius: 26).fill()
        // green = fine, orange + hopping = something needs you, grey = cannot read data
        let body = failed ? NSColor.systemGray : (counts.must > 0 ? NSColor.systemOrange : NSColor.systemGreen)
        let r = NSRect(x: 8, y: 8 + hop, width: 36, height: 34)
        body.setFill(); NSBezierPath(roundedRect: r, xRadius: 15, yRadius: 15).fill()
        NSColor.black.setFill()
        for dx in [CGFloat(10), 22] {
            NSBezierPath(roundedRect: NSRect(x: r.minX + dx, y: r.minY + 16, width: 5, height: blink ? 1.5 : 7),
                         xRadius: 2.5, yRadius: 2.5).fill()
        }
        let big: [NSAttributedString.Key: Any] = [.font: NSFont.monospacedDigitSystemFont(ofSize: 15, weight: .semibold),
                                                   .foregroundColor: NSColor.white]
        let small: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 11),
                                                     .foregroundColor: NSColor(white: 0.7, alpha: 1)]
        let line = NSMutableAttributedString(string: counts.lanes, attributes: big)
        line.append(NSAttributedString(string: " lanes  ", attributes: small))
        line.append(NSAttributedString(string: counts.live, attributes: big))
        line.append(NSAttributedString(string: " running", attributes: small))
        line.draw(at: NSPoint(x: 54, y: 17))
        if counts.must > 0 {
            let s = "\(counts.must)" as NSString
            let attrs: [NSAttributedString.Key: Any] = [.font: NSFont.boldSystemFont(ofSize: 13), .foregroundColor: NSColor.white]
            let w = max(24, s.size(withAttributes: attrs).width + 12)
            let badge = NSRect(x: bounds.maxX - w - 10, y: 14, width: w, height: 24)
            NSColor.systemRed.setFill(); NSBezierPath(roundedRect: badge, xRadius: 12, yRadius: 12).fill()
            s.draw(at: NSPoint(x: badge.midX - s.size(withAttributes: attrs).width / 2, y: badge.minY + 4), withAttributes: attrs)
        }
    }

    override func mouseDown(with e: NSEvent) { downAt = NSEvent.mouseLocation; dragged = false }
    override func mouseDragged(with e: NSEvent) {
        guard let start = downAt, let w = window else { return }
        let p = NSEvent.mouseLocation
        if !dragged && hypot(p.x - start.x, p.y - start.y) < 3 { return }
        dragged = true
        w.setFrameOrigin(NSPoint(x: w.frame.minX + p.x - start.x, y: w.frame.minY + p.y - start.y))
        downAt = p
    }
    override func mouseUp(with e: NSEvent) { if !dragged { onClick?() }; downAt = nil }
    override func rightMouseDown(with e: NSEvent) { onMenu?(e) }
    override func acceptsFirstMouse(for e: NSEvent?) -> Bool { true }
}

final class Panel: NSPanel { override var canBecomeKey: Bool { true } }

let page = """
<!doctype html><html><head><meta charset="utf-8"><style>
:root{color-scheme:dark}body{margin:0;font:13px -apple-system,sans-serif;color:#eee;background:transparent}
.wrap{background:rgba(28,28,30,.96);border-radius:14px;height:100vh;box-sizing:border-box;overflow:auto;padding:12px 14px}
.stats{display:flex;gap:6px;margin-bottom:10px}.stat{flex:1;background:#2c2c2e;border-radius:8px;padding:6px 8px}
.stat b{display:block;font-size:18px;font-variant-numeric:tabular-nums}.stat span{color:#999;font-size:11px}
h3{font-size:12px;color:#999;margin:14px 0 6px}.card{background:#2c2c2e;border-radius:8px;padding:8px 10px;margin-bottom:6px}
.card.hard{border-left:3px solid #ff453a}.rec{color:#8fd48f;margin-top:4px}.m{color:#888;font-size:11px}
.empty{color:#777}.err{color:#ff8a80}
</style></head><body><div class="wrap" id="root">loading…</div><script>
function esc(s){return String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function render(d){
  const r=document.getElementById('root');
  if(d.error){r.innerHTML='<div class="err">'+esc(d.error)+'</div>';return}
  const c=d.counts, s=(n,l)=>'<div class="stat"><b>'+n+'</b><span>'+l+'</span></div>';
  let h='<div class="stats">'+s(c.lanes,'lanes')+s(c.live,'running')+s(c.working,'in progress')
       +s(c.awaiting_release,'to release')+s(c.done_today,'done today')+'</div>';
  const hard=(d.decisions||[]).filter(x=>x.hard), soft=(d.decisions||[]).filter(x=>!x.hard);
  h+='<h3>Must be you ('+hard.length+')</h3>'+(hard.map(x=>'<div class="card hard">'+esc(x.question)+'<div class="rec">Recommend: '+esc(x.recommendation)+'</div></div>').join('')||'<div class="empty">Nothing. The script and the coordinator are moving things.</div>');
  h+='<h3>Will follow the recommendation in 3 min ('+soft.length+')</h3>'+soft.map(x=>'<div class="card">'+esc(x.question)+'<div class="rec">Recommend: '+esc(x.recommendation)+'</div></div>').join('');
  h+='<div class="m">updated '+esc(d.updated_at)+'</div>';
  r.innerHTML=h;
}
</script></body></html>
"""

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    var panel: Panel!, pet: PetView!, web: WKWebView!
    var expanded = false, pageReady = false, lastJSON: String?, tick = 0

    func applicationDidFinishLaunching(_ n: Notification) {
        panel = Panel(contentRect: NSRect(origin: .zero, size: pillSize),
                      styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        panel.isOpaque = false; panel.backgroundColor = .clear; panel.hasShadow = true; panel.hidesOnDeactivate = false
        let content = NSView(frame: NSRect(origin: .zero, size: pillSize))
        panel.contentView = content
        pet = PetView(frame: NSRect(origin: .zero, size: pillSize))
        pet.onClick = { [weak self] in self?.toggle() }
        pet.onMenu = { [weak self] e in self?.showMenu(e) }
        content.addSubview(pet)
        web = WKWebView(frame: .zero)
        web.setValue(false, forKey: "drawsBackground")
        web.navigationDelegate = self
        web.isHidden = true
        web.loadHTMLString(page, baseURL: nil)
        content.addSubview(web)
        let screen = NSScreen.main!.visibleFrame
        panel.setFrameTopLeftPoint(NSPoint(x: screen.maxX - pillSize.width - 16, y: screen.maxY - 12))
        layout(); panel.orderFrontRegardless()
        refresh()
        Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in self?.refresh() }
        Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.tick += 1
            self.pet.blink = self.tick % 16 == 0
            self.pet.hop = self.pet.counts.must > 0 ? abs(sin(CGFloat(self.tick) * 0.8)) * 3 : 0
        }
    }

    func layout() {
        let top = panel.frame.maxY, left = panel.frame.minX
        let size = expanded ? NSSize(width: listSize.width, height: pillSize.height + 6 + listSize.height) : pillSize
        panel.setFrame(NSRect(x: left, y: top - size.height, width: size.width, height: size.height), display: true)
        pet.frame = NSRect(x: 0, y: size.height - pillSize.height, width: pillSize.width, height: pillSize.height)
        web.frame = NSRect(x: 0, y: 0, width: listSize.width, height: listSize.height)
        web.isHidden = !expanded
    }

    func toggle() { expanded.toggle(); layout(); push() }

    func showMenu(_ e: NSEvent) {
        let m = NSMenu()
        m.addItem(withTitle: "Refresh", action: #selector(refreshNow), keyEquivalent: "").target = self
        m.addItem(withTitle: "Open BOARD.md", action: #selector(openBoard), keyEquivalent: "").target = self
        m.addItem(.separator())
        m.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
        NSMenu.popUpContextMenu(m, with: e, for: pet)
    }
    @objc func refreshNow() { refresh() }
    @objc func openBoard() { NSWorkspace.shared.open(ledgerDir.appendingPathComponent("BOARD.md")) }

    func refresh() {
        let url = ledgerDir.appendingPathComponent("pet.json")
        guard let data = try? Data(contentsOf: url),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let c = obj["counts"] as? [String: Any] else {
            pet.failed = true
            lastJSON = "{\"error\":\"cannot read \(url.path)\"}"
            push(); return
        }
        pet.failed = false
        pet.counts = Counts(lanes: "\(c["lanes"] ?? "?")", live: "\(c["live"] ?? "?")", must: c["must"] as? Int ?? 0)
        lastJSON = String(data: data, encoding: .utf8)
        push()
    }

    func push() {
        guard pageReady, expanded, let j = lastJSON else { return }
        web.evaluateJavaScript("render(\(j))")
    }

    func webView(_ w: WKWebView, didFinish n: WKNavigation!) { pageReady = true; push() }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let delegate = App()
app.delegate = delegate
app.run()
