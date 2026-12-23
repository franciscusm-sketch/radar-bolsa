import yfinance as yf
T=["SPY","AMT","MHK","JKHY","NVDA"]
for k in (dict(period="6mo"),dict(period="1mo"),dict(start="2026-12-14",end="2026-12-23"),dict(start="2026-12-14",end="2026-12-24"),dict(period="5d",interval="60m"),dict(period="5d",interval="1d",prepost=True)):
    d=yf.download(T,auto_adjust=True,progress=False,multi_level_index=True,**k)
    x=d["Close"]; v=d["Volume"]
    if k.get("interval")=="60m": x=x.tz_convert("America/New_York"); v=v.tz_convert("America/New_York"); x,v=x.groupby(x.index.date).last(),v.groupby(v.index.date).sum()
    print(k); print(x.tail(3).round(2).to_string()); print(v.tail(3).to_string())
