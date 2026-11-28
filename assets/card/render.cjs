// The host-headroom card picture (1200x630): the link preview for the website
// (docs/assets/social-card.jpg) and the GitHub repository's social preview.
// The look is described in BRAND.md ("Card pictures").
//
// Run it from the repo root with Playwright installed (npm i playwright):
//
//   PLAYWRIGHT=/path/to/node_modules/playwright node assets/card/render.cjs [out.png]
//   sips -s format jpeg -s formatOptions 85 out.png --out docs/assets/social-card.jpg
//
// PLAYWRIGHT defaults to ~/.cache/proofs-playwright/node_modules/playwright; out.png
// defaults to social-card.png in the system temp folder. It uses the installed
// Google Chrome, always launched with --disable-features=MacAppCodeSignClone: without
// it, Chrome on macOS copies itself at every launch and a copy can be left behind
// (what host-headroom's chrome_copies check finds). Inter and JetBrains Mono come
// from Google Fonts at render time, so it needs a network connection.
const os = require('os');
const path = require('path');
const { chromium } = require(process.env.PLAYWRIGHT ||
  path.join(os.homedir(), '.cache/proofs-playwright/node_modules/playwright'));

const OUT = path.resolve(process.argv[2] || path.join(os.tmpdir(), 'social-card.png'));

const FONT = '<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Inter:wght@500;600;700;800;900&family=JetBrains+Mono:wght@500;600&display=block" rel="stylesheet">';

const CSS = `
*{box-sizing:border-box;margin:0;padding:0}
body{width:1200px;height:630px;overflow:hidden}
.og{position:relative;width:1200px;height:630px;overflow:hidden;font-family:Inter,"SF Pro Display",-apple-system,system-ui,sans-serif;color:#fff;
  background:radial-gradient(110% 130% at 88% 0%,#1e3a66 0%,#152a4a 40%,#0f1d33 72%,#0b1526 100%)}
.txt{position:absolute;left:84px;top:0;bottom:0;width:600px;display:flex;flex-direction:column;justify-content:center}
.t{font-weight:800;font-size:112px;line-height:.95;letter-spacing:-.035em}
.tag{margin-top:34px;font-weight:700;font-size:44px;line-height:1.2;letter-spacing:-.01em}
.mark{width:88px;height:88px;margin-bottom:26px}
.panel{position:absolute;left:720px;top:48px;width:420px;height:640px;border-radius:34px;background:#faf8f2;box-shadow:0 30px 80px rgba(0,0,0,.35);padding:34px 32px;color:#1f2a24}
.bar{height:22px;border-radius:11px;background:#e7e1d5;margin-bottom:16px}
.chip{position:absolute;border-radius:20px;padding:24px 30px 26px;box-shadow:0 18px 40px rgba(0,0,0,.28)}
.chip i{display:block;font-style:normal;font-family:"JetBrains Mono",ui-monospace,Menlo,monospace;font-size:19px;letter-spacing:.14em;opacity:.78;margin-bottom:16px}
.chip b{display:block;font-weight:700;font-size:33px;line-height:1.15;letter-spacing:-.01em}
.cream{background:#f8f5ee;color:#1f2a24;transform:rotate(3deg)}
.blue{background:#0071e3;color:#fff;transform:rotate(-4deg)}
.ph{font-weight:800;font-size:22px;letter-spacing:.08em;color:#7a7468;margin-bottom:18px;font-family:"JetBrains Mono",monospace}
.mlab{display:flex;justify-content:space-between;font-weight:700;font-size:24px;margin:6px 0 12px}
.mlab span{font-family:"JetBrains Mono",monospace;font-weight:600;font-size:20px;color:#7a7468}
.meter{height:30px;border-radius:15px;background:#ece6da;overflow:hidden;margin-bottom:26px}
.meter div{height:100%;border-radius:15px;background:#0071e3}
.room{position:absolute;left:32px;top:318px;display:inline-flex;align-items:center;gap:14px;margin-top:8px;padding:16px 26px;border-radius:999px;background:#0071e3;color:#fff;font-weight:800;font-size:30px;letter-spacing:.04em;box-shadow:0 0 0 12px rgba(75,163,255,.22),0 0 40px 14px rgba(75,163,255,.4)}
`;

const MARK = `<svg class="mark" viewBox="0 0 64 64"><path d="M6 7 H58" stroke="#fff" stroke-width="4" stroke-linecap="round"/><path d="M32 13 V30 M27.5 17.5 L32 13 L36.5 17.5 M27.5 25.5 L32 30 L36.5 25.5" fill="none" stroke="#4ba3ff" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/><rect x="10" y="37" width="44" height="8" rx="4" fill="none" stroke="#fff" stroke-width="3.2" opacity=".5"/><rect x="10" y="49" width="44" height="10" rx="4" fill="none" stroke="#fff" stroke-width="3.5"/></svg>`;

const CARD = `<div class="og">
  <div class="txt">${MARK}<div class="t">host-<br>headroom</div><div class="tag">Is there room for<br>one more agent?</div></div>
  <div class="panel"><div class="ph">IS THERE ROOM?</div>
    <div class="mlab">Memory <span>8 GB</span></div><div class="meter"><div style="width:58%"></div></div>
    <div class="mlab">Disk <span>256 GB</span></div><div class="meter"><div style="width:61%"></div></div>
    <div class="bar" style="width:70%"></div><div class="bar" style="width:52%"></div>
    <div class="room">ROOM FOR 3</div></div>
  <div class="chip blue" style="left:630px;top:462px;width:310px"><i>FIX 1</i><b>Test run stuck<br>for three days</b></div>
  <div class="chip cream" style="left:965px;top:440px;width:215px"><i>FIX 2</i><b>14.6 GB<br>log file</b></div>
</div>`;

(async () => {
  const browser = await chromium.launch({ channel: 'chrome', args: ['--disable-features=MacAppCodeSignClone'] });
  const page = await browser.newPage({ viewport: { width: 1200, height: 630 } });
  await page.setContent(`<!doctype html><html><head>${FONT}<style>${CSS}</style></head><body>${CARD}</body></html>`, { waitUntil: 'networkidle' });
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: OUT, clip: { x: 0, y: 0, width: 1200, height: 630 } });
  await browser.close();
  console.log(OUT);
})();
