"use client";

import { useEffect, useState, useRef } from "react";
import { fetchJSON } from "@/lib/api";

type Position = {
  order_id: string; symbol: string; direction: string; quantity?: number;
  entry_price: number; current_price?: number; sl_price?: number;
  target_price?: number; exit_price?: number; pnl: number; exit_reason?: string; quote_time?: string|null; peak_price?: number; estimated_cost?: number; estimated_net_pnl?: number;
};
type AgentReport = {underlying?:string; paper_execution?:{action:string;reason?:string;order_id?:string};action:string; candidate?:string; contract?:string; reason:string; timestamp?:string; reports?:{agent:string;direction:string;confidence:number;evidence:string[]}[]};
type Spread = {order_id:string; strategy:string; underlying:string; expiry:string; quantity:number; credit:number; reserved_loss:number; legs:{symbol:string;side:string;price:number}[]; status:string; entry_time:string; exit_time?:string; exit_prices?:number[]; gross?:number; cost?:number; net?:number; exit_reason?:string};
type Status = {
  spread_entry_enabled?:boolean; open_spreads?:Spread[]; closed_spreads?:Spread[];
  agent_report?: AgentReport;
  agent_reports?: AgentReport[];
  connected_paper: boolean; entry_enabled: boolean; connected: boolean;
  persistence_ready: boolean; halted: boolean; halt_reason: string;
  daily_pnl: number; daily_estimated_costs?: number; daily_estimated_net_pnl?: number; trade_count: number; max_daily_loss: number;
  max_concurrent: number; trading_day: string;
  open_positions: Position[]; closed_positions: Position[];
};
type Instrument = {symbol: string; expiry: string; strike: number; side: string; lot_size: number};
type Preview = {preview: {symbol: string; quantity: number; lot_size: number; entry_premium: number; sl_price: number; target_price: number}; estimated_cost: number; planned_loss: number};
type Intent = { key: string; symbol: string; lots: number };
const money = (n?: number) => n == null ? "—" : n.toFixed(2);
const storageKey = "connected-paper-pending-entry-v1";

export default function PaperPage() {
  const [status, setStatus] = useState<Status | null>(null);
  const [fresh, setFresh] = useState(false);
  const [symbol, setSymbol] = useState("");
  const [query, setQuery] = useState("NIFTY");
  const [spot, setSpot] = useState<{underlying:string; price:number; timestamp:string|null; fresh:boolean; market_open:boolean}|null>(null);
  const [expiry, setExpiry] = useState("");
  const [strike, setStrike] = useState("");
  const [side, setSide] = useState("CE");
  const [instruments, setInstruments] = useState<Instrument[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [quote, setQuote] = useState<{symbol:string; last_price:number; timestamp:string|null; fresh:boolean; session_window:boolean}|null>(null);
  const [loadingQuote, setLoadingQuote] = useState(false);
  const [lots, setLots] = useState("1");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState<Intent | null>(null);
  const inFlight = useRef(false);
  async function refresh() {
    try {
      setStatus(await fetchJSON<Status>("/api/broker/paper/status"));
      setFresh(true);
    } catch { setFresh(false); }
  }
  useEffect(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      if (saved) {
        const intent = JSON.parse(saved) as Intent;
        setPending(intent); setSymbol(intent.symbol); setLots(String(intent.lots));
      }
    } catch { setMessage("Could not recover pending request; reconcile before entry."); }
    void refresh();
    const timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  }, []);
  async function command(path: string, body: object, intent?: Intent) {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true);
    try {
      const response = await fetch(path, {
        method: "POST", headers: {
          "Content-Type": "application/json",
          ...(intent ? {"Idempotency-Key": intent.key} : {}),
        }, body: JSON.stringify(body),
      });
      const result = await response.json();
      setMessage(JSON.stringify(result));
      if (intent && (result.action === "executed" || result.action === "duplicate")) {
        localStorage.removeItem(storageKey); setPending(null);
      }
    } catch { setMessage("Outcome unknown. Reconcile or retry the same request; do not create a new order."); }
    finally { inFlight.current = false; setBusy(false); await refresh(); }
  }
  const ready = fresh && status?.connected_paper && status.entry_enabled &&
    status.connected && status.persistence_ready && !status.halted;
  const valid = symbol.startsWith("NFO:") && Number.isSafeInteger(Number(lots)) && Number(lots) > 0;
  const control = fresh && status?.connected_paper && !busy;
  async function search(underlying = query) {
    setLoadingQuote(true); setInstruments([]); setPreview(null); setQuote(null); setSpot(null); setSymbol(""); setExpiry(""); setStrike("");
    try {
      const result = await fetchJSON<{instruments: Instrument[]; truncated: boolean}>("/api/broker/paper/instruments?q=" + encodeURIComponent(underlying.trim()));
      setInstruments(result.instruments);
      const firstExpiry = result.instruments[0]?.expiry ?? "";
      setExpiry(firstExpiry);
      try {
        const data = await fetchJSON<{underlying:string; price:number; timestamp:string|null; fresh:boolean; market_open:boolean}>("/api/broker/paper/spot?underlying="+encodeURIComponent(underlying));
        setSpot(data);
        const candidates = result.instruments.filter(i=>i.expiry===firstExpiry && i.side===side);
        const nearest = candidates.reduce<Instrument|undefined>((best,i)=>!best || Math.abs(i.strike-data.price)<Math.abs(best.strike-data.price)?i:best,undefined);
        if (nearest) {setStrike(String(nearest.strike));setSymbol(nearest.symbol);}
      } catch { /* Contracts remain selectable without spot. */ }
      setMessage(result.truncated ? "First 100 matches. Refine search for more specific contracts." : result.instruments.length + " contracts found.");
    } catch { setMessage("Instrument search unavailable."); }
    finally { setLoadingQuote(false); }
  }
  async function viewQuote() {
    setLoadingQuote(true); setQuote(null);
    try {
      setQuote(await fetchJSON("/api/broker/paper/quote?symbol="+encodeURIComponent(symbol)));
    } catch { setMessage("Last quote unavailable."); }
    finally { setLoadingQuote(false); }
  }
  async function previewOrder() {
    setLoadingQuote(true); setPreview(null);
    try {
      const response = await fetch("/api/broker/paper/preview", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({symbol,lots:Number(lots)})});
      const result = await response.json();
      if (!response.ok) {setMessage(result.error || "Preview unavailable"); return;}
      setPreview(result as Preview);
    } catch { setMessage("Quote preview unavailable."); }
    finally { setLoadingQuote(false); }
  }
  const expiries = [...new Set(instruments.map(i=>i.expiry))].sort();
  const strikes = [...new Set(instruments.filter(i=>i.expiry===expiry && i.side===side).map(i=>i.strike))].sort((a,b)=>a-b);
  const selected = instruments.find(i=>i.symbol===symbol);
  const atm = spot && strikes.length ? strikes.reduce((best,s)=>Math.abs(s-spot.price)<Math.abs(best-spot.price)?s:best) : null;
  const moneyness = (s:number) => !spot ? "" : s===atm ? " · ATM (nearest)" : (side==="CE"?s<spot.price:s>spot.price) ? " · ITM" : " · OTM";
  function selectContract(e: string, s: string, t: string) {
    setExpiry(e); setStrike(s); setSide(t); setPreview(null);
    setSymbol(instruments.find(i=>i.expiry===e && String(i.strike)===s && i.side===t)?.symbol ?? "");
  }
  function enter() {
    if (!ready || !valid || busy || pending || loadingQuote || !preview) return;
    if (!window.confirm("Submit simulated BUY? No real broker order will be sent.")) return;
    const intent = {key: crypto.randomUUID(), symbol: symbol.trim(), lots: Number(lots)};
    try { localStorage.setItem(storageKey, JSON.stringify(intent)); }
    catch { setMessage("Cannot persist request ID. Entry blocked."); return; }
    setPending(intent);
    void command("/api/broker/paper/enter", {symbol: intent.symbol, lots: intent.lots}, intent);
  }
  const btn = "px-3 py-2 border border-slate-600 rounded disabled:opacity-40";
  return <main className="p-5 space-y-5 text-sm">
    <header><h1 className="text-xl font-bold">Connected Paper Trading</h1>
      <p className="text-slate-400">Kite market data · Simulated execution · Live orders locked</p>
      <p>{!fresh ? "Status unavailable / stale" : status?.connected_paper ? "Connected paper deployment" : "Offline / simulation deployment"}</p>
      {status?.halted && <p className="text-amber-400">HALTED: {status.halt_reason}</p>}
    </header>
    <section className="border border-slate-700 rounded p-4 space-y-2">
      <h2 className="font-semibold">Agentic trading — development status</h2>
      <p>Paper agent pipeline · autonomous entry requires explicit configuration.</p>
      <p>{fresh && status?.agent_report ? status.agent_report.reason : "Agent evidence unavailable"}</p>
      {fresh && (status?.agent_reports ?? []).map((report,i)=><div key={report.underlying ?? i} className="border-t border-slate-700 py-2">
        <p>{report.underlying} · {report.timestamp ?? "—"} · {report.candidate ?? "NO_TRADE"} · {report.contract ?? "—"}</p>
        <p>{report.reason}</p>
        <p>Paper execution: {report.paper_execution?.action ?? "Not attempted"} {report.paper_execution?.reason ?? ""} {report.paper_execution?.order_id ?? ""}</p>
        {report.reports?.map(r=><div key={r.agent}><p>{r.agent}: {r.direction} · heuristic {r.confidence}</p><p className="text-slate-400">{r.evidence.join(" · ")}</p></div>)}
      </div>)}
    </section>
    <section className="grid grid-cols-2 lg:grid-cols-4 gap-3">
      {[
        ["Daily realized P&L (gross)", money(status?.daily_pnl)],
        ["Estimated charges", money(status?.daily_estimated_costs)],
        ["Estimated net P&L", money(status?.daily_estimated_net_pnl)],
        ["Trades today", status?.trade_count ?? "—"],
        ["Daily loss limit", money(status?.max_daily_loss)],
        ["Persistence", status?.persistence_ready ? "Ready" : "Unavailable"],
      ].map(([label,value]) => <div key={label} className="border border-slate-700 p-3 rounded"><p className="text-slate-400">{label}</p><p className="text-xl">{value}</p></div>)}
    </section>
    <section className="border border-slate-700 rounded p-4 space-y-3">
      <h2 className="font-semibold">Manual paper BUY</h2>
      <p className="text-slate-400">Search active options or enter an exact NFO symbol. Preview is indicative; the server revalidates the quote and risk on entry.</p>
      <div className="flex flex-wrap gap-2">
        <select aria-label="Underlying" className="bg-slate-900 border border-slate-600 p-2 rounded appearance-none" value={query} disabled={!control || loadingQuote || !!pending || busy} onChange={e=>{setQuery(e.target.value);void search(e.target.value);}}>
          {["NIFTY","BANKNIFTY","FINNIFTY","MIDCPNIFTY","NIFTYNXT50"].map(n=><option key={n}>{n}</option>)}
        </select>
        <button className={btn} disabled={!control || loadingQuote || !!pending} onClick={()=>void search()}>Load contracts</button>
        <select aria-label="Expiry" className="bg-slate-900 border border-slate-600 p-2 rounded appearance-none" value={expiry} disabled={!control || loadingQuote || !!pending} onChange={e=>selectContract(e.target.value,"",side)}>
          <option value="">Select expiry</option>{expiries.map(e=><option key={e}>{e}</option>)}
        </select>
        <select aria-label="Option type" className="bg-slate-900 border border-slate-600 p-2 rounded appearance-none" value={side} disabled={!control || loadingQuote || !!pending} onChange={e=>selectContract(expiry,strike,e.target.value)}>
          <option value="CE">CE — Call</option><option value="PE">PE — Put</option>
        </select>
        <select aria-label="Strike" className="bg-slate-900 border border-slate-600 p-2 rounded appearance-none" value={strike} disabled={!control || loadingQuote || !!pending} onChange={e=>selectContract(expiry,e.target.value,side)}>
          <option value="">Select strike</option>{strikes.map(s=><option key={s} value={s}>{s}{moneyness(s)}</option>)}
        </select>
        {selected && <span className="p-2">Lot size: {selected.lot_size}</span>}
      </div>
      {spot && spot.underlying===query && <p className="text-slate-300">{spot.underlying} spot: {money(spot.price)} · ATM: {atm ?? "—"} · {!spot.market_open ? "Outside configured session — indicative only" : spot.fresh ? "Fresh at retrieval" : "Stale / unknown freshness"} · {spot.timestamp ?? "Timestamp unavailable"}</p>}
      <div className="flex flex-wrap gap-2">
        <input aria-label="NFO symbol" className="bg-slate-900 border border-slate-600 p-2" placeholder="NFO:tradingsymbol" value={symbol} disabled={!!pending || busy || loadingQuote} onChange={e=>{setSymbol(e.target.value);setPreview(null);}}/>
        <input aria-label="Lots" className="bg-slate-900 border border-slate-600 p-2 w-24" type="number" min="1" step="1" value={lots} disabled={!!pending || busy || loadingQuote} onChange={e=>{setLots(e.target.value);setPreview(null);}}/>
        <button className={btn} disabled={!control || !valid || loadingQuote || !!pending} onClick={()=>void viewQuote()}>View last price</button>
        <button className={btn} disabled={!control || !valid || loadingQuote || !!pending} onClick={()=>void previewOrder()}>Preview quote</button>
        <button className={btn} disabled={!ready || !valid || busy || !!pending || loadingQuote || !preview} onClick={enter}>Paper BUY</button>
        {pending && <button className={btn} disabled={!control} onClick={()=>void command("/api/broker/paper/request-status",{symbol:pending.symbol,lots:pending.lots},pending)}>Check request status</button>}
        {pending && <button className={btn} disabled={!control || !status?.entry_enabled} onClick={()=>{if(window.confirm("Retry this exact request? If not previously committed, it may create a simulated trade.")) void command("/api/broker/paper/enter",{symbol:pending.symbol,lots:pending.lots},pending);}}>Retry same request</button>}
      </div>
      {quote && quote.symbol===symbol && <div className="border border-slate-700 p-3 rounded"><p>Last traded price: ₹{money(quote.last_price)} — indicative only</p><p>Exchange timestamp: {quote.timestamp ?? "Unknown"}</p><p>{quote.fresh ? "Fresh at retrieval" : "Stale or unknown freshness"} · {quote.session_window ? "Within configured entry window (calendar not verified)" : "Outside configured entry window"}</p></div>}
      {status?.connected_paper && !status.entry_enabled && <p className="text-amber-400">Paper entry disabled by deployment configuration.</p>}
      {preview && <div className="border border-slate-700 p-3 rounded">
        <p>Indicative quote — not a guaranteed fill</p>
        <p>Lot size: {preview.preview.lot_size} · Quantity: {preview.preview.quantity}</p>
        <p>Ask: ₹{money(preview.preview.entry_premium)} · SL: ₹{money(preview.preview.sl_price)} · Target: ₹{money(preview.preview.target_price)}</p>
        <p>Capital: ₹{money(preview.estimated_cost)} · Planned loss: ₹{money(preview.planned_loss)} (before charges; actual loss may exceed stop)</p>
      </div>}
      {pending && <p className="text-amber-400">Pending request: {pending.key}. A retry can execute if the original request never committed.</p>}
      <div className="flex flex-wrap gap-2">
        <button className={btn} disabled={!control} onClick={()=>{if(window.confirm("Halt paper trading and request exits?")) void command("/api/broker/kill",{});}}>Kill switch</button>
        <button className={btn} disabled={!control || !status?.persistence_ready} onClick={()=>{if(window.confirm("Resume paper trading after reviewing recovered positions?")) void command("/api/broker/resume",{});}}>Resume</button>
        <button className={btn} disabled={!control} onClick={async()=>{try{setMessage(JSON.stringify(await fetchJSON("/api/broker/reconcile")));}catch{setMessage("Reconciliation unavailable");}}}>Reconcile</button>
      </div>
      <p role="status" className="break-all text-slate-300">{message}</p>
    </section>
    <section className="border border-slate-700 rounded p-4 space-y-3">
      <h2 className="font-semibold">Defined-risk paper spreads</h2>
      <p>Automatic spread entry: {fresh && status ? status.spread_entry_enabled ? "Configured on" : "Disabled" : "Unknown"}. Entry is controlled by deployment configuration, not this dashboard.</p>
      <p className="text-slate-400">Both legs exit together using fresh market depth. No live broker orders.</p>
      {!fresh && <p className="text-amber-400">Portfolio status stale; exit controls disabled.</p>}
      {(status?.open_spreads ?? []).map(g=><div key={g.order_id} className="border border-slate-600 rounded p-3 space-y-2">
        <p className="font-semibold">{g.underlying} · {g.strategy} · {g.expiry}</p>
        <p>Quantity per leg: {g.quantity} · Entry credit: ₹{money(g.credit)} · Estimated reserved loss: ₹{money(g.reserved_loss)}</p>
        {g.legs.map(l=><p key={l.symbol}>{l.side} {l.symbol} @ ₹{money(l.price)}</p>)}
        <p>Entry: {g.entry_time} · {g.order_id}</p>
        <button className={btn} disabled={!control || !status?.persistence_ready} onClick={()=>{if(window.confirm("Close both simulated spread legs atomically at fresh executable quotes?")) void command("/api/broker/exit",{order_id:g.order_id});}}>Exit both legs</button>
      </div>)}
      {fresh && !(status?.open_spreads ?? []).length && <p>No open spreads reported.</p>}
      <h3 className="font-semibold">Closed spreads</h3>
      {(status?.closed_spreads ?? []).map(g=><div key={g.order_id} className="border-t border-slate-700 py-2">
        <p>{g.underlying} · {g.strategy} · {g.exit_reason} · {g.exit_time}</p>
        <p>Gross ₹{money(g.gross)} · Estimated charges ₹{money(g.cost)} · Net ₹{money(g.net)}</p>
        {g.legs.map((l,i)=><p key={l.symbol}>{l.side} {l.symbol} · Entry ₹{money(l.price)} · Exit ₹{money(g.exit_prices?.[i])}</p>)}
      </div>)}
    </section>
    <section className="overflow-x-auto"><h2 className="font-semibold mb-2">Open positions</h2>
      <table className="w-full text-left"><thead><tr>{["Symbol","Qty","Entry","Last mark","SL","Target","Gross P&L","Action"].map(h=><th key={h} className="p-2">{h}</th>)}</tr></thead>
        <tbody>{status?.open_positions.map(p=><tr key={p.order_id} className="border-t border-slate-700"><td className="p-2">{p.symbol}</td><td>{p.quantity}</td><td>{money(p.entry_price)}</td><td>{money(p.current_price)}<div className="text-xs text-slate-400">{p.quote_time ?? "Unmarked"}</div></td><td>{money(p.sl_price)}</td><td>{money(p.target_price)}</td><td>{money(p.pnl)}</td><td><button className={btn} disabled={!control || !status.persistence_ready} onClick={()=>{if(window.confirm("Exit this simulated position at a fresh bid?")) void command("/api/broker/exit",{order_id:p.order_id});}}>Exit</button></td></tr>)}</tbody>
      </table>
      {!status?.open_positions.length && <p className="text-slate-400">No open positions reported.</p>}
    </section>
    <section className="overflow-x-auto"><h2 className="font-semibold mb-2">Closed positions</h2>
      <table className="w-full text-left"><thead><tr>{["Symbol","Entry","Exit","Gross P&L","Est. charges","Est. net P&L","Reason"].map(h=><th key={h} className="p-2">{h}</th>)}</tr></thead>
        <tbody>{status?.closed_positions.map(p=><tr key={p.order_id} className="border-t border-slate-700"><td className="p-2">{p.symbol}</td><td>{money(p.entry_price)}</td><td>{money(p.exit_price)}</td><td>{money(p.pnl)}</td><td>{money(p.estimated_cost)}</td><td>{money(p.estimated_net_pnl)}</td><td>{p.exit_reason}</td></tr>)}</tbody>
      </table>
    </section>
  </main>;
}
