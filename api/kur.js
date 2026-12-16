export default async function handler(req, res) {
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.setHeader("Cache-Control", "s-maxage=90, stale-while-revalidate=30");

  const semboller = {
    USD: "USDTRY=X",
    EUR: "EURTRY=X",
    GBP: "GBPTRY=X",
    CHF: "CHFTRY=X",
    CAD: "CADTRY=X",
    AUD: "AUDTRY=X",
    JPY: "JPYTRY=X",
    SAR_USD: "SAR=X",
    XAU_ONS: "GC=F",
    XAG_ONS: "SI=F",
    XPT_ONS: "PL=F",
    XPD_ONS: "PA=F"
  };

  const onsGram = 31.1034768;
  const kurlar = {};

  try {
    await Promise.all(
      Object.entries(semboller).map(async ([kod, yfSym]) => {
        const url = `https://query1.finance.yahoo.com/v8/finance/chart/${encodeURIComponent(yfSym)}?interval=1d&range=1d`;
        const r = await fetch(url, {
          headers: { "User-Agent": "Mozilla/5.0" }
        });
        if (!r.ok) return;
        const j = await r.json();
        const price = j?.chart?.result?.[0]?.meta?.regularMarketPrice;
        if (typeof price === "number" && price > 0) {
          kurlar[kod] = price;
        }
      })
    );

    const usdTry = kurlar.USD || 0;
    // Uygulamada JPY "100 Yen" birimiyle gösterilir (masaüstü ile aynı)
    if (kurlar.JPY) kurlar.JPY = kurlar.JPY * 100;
    // SAR=X: 1 USD kaç Riyal -> SAR/TRY = USD/TRY ÷ USD/SAR (masaüstü ile aynı yöntem)
    if (usdTry > 0 && kurlar.SAR_USD) kurlar.SAR = usdTry / kurlar.SAR_USD;
    delete kurlar.SAR_USD;
    if (usdTry > 0) {
      if (kurlar.XAU_ONS) kurlar.XAU = (kurlar.XAU_ONS * usdTry) / onsGram;
      if (kurlar.XAG_ONS) kurlar.XAG = (kurlar.XAG_ONS * usdTry) / onsGram;
      if (kurlar.XPT_ONS) kurlar.XPT = (kurlar.XPT_ONS * usdTry) / onsGram;
      if (kurlar.XPD_ONS) kurlar.XPD = (kurlar.XPD_ONS * usdTry) / onsGram;
    }

    delete kurlar.XAU_ONS;
    delete kurlar.XAG_ONS;
    delete kurlar.XPT_ONS;
    delete kurlar.XPD_ONS;

    if (!Object.keys(kurlar).length) {
      return res.status(502).json({ ok: false, error: "Kur verisi alınamadı." });
    }

    return res.status(200).json({ ok: true, kurlar });
  } catch (err) {
    return res.status(500).json({ ok: false, error: err.message || "Sunucu hatası" });
  }
}