"use client";

import { useEffect, useState, useRef } from "react";
import { fetchJSON } from "@/lib/api";

type Position = {
  order_id: string; symbol: string; direction: string; quantity?: number;
  entry_price: number; current_price?: number; sl_price?: number;
  target_price?: number; exit_price?: number; pnl: number; exit_reason?: string;
};
type Status = {
  connected_paper: boolean; entry_enabled: boolean; connected: boolean;
  persistence_ready: boolean; halted: boolean; halt_reason: string;
  daily_pnl: number; trade_count: number; max_daily_loss: number;
  max_concurrent: number; trading_day: string;
  open_positions: Position[]; closed_positions: Position[];
};
type Intent = { key: string; symbol: string; lots: number };
const money = (n?: number) => n == null ? "—" : n.toFixed(2);
const storageKey = "connected-paper-pending-entry-v1";

export default function PaperPage() {
  const [status, setStatus] = useState<Status | null>(null);
  const [fresh, setFresh] = useState(false);
  const [symbol, setSymbol] = useState("");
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
  function enter() {
    if (!ready || !valid || busy || pending) return;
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
    <section className="grid grid-cols-2 lg:grid-cols-4 gap-3">
      {[
        ["Daily realized P&L (gross)", money(status?.daily_pnl)],
        ["Trades today", status?.trade_count ?? "—"],
        ["Daily loss limit", money(status?.max_daily_loss)],
        ["Persistence", status?.persistence_ready ? "Ready" : "Unavailable"],
      ].map(([label,value]) => <div key={label} className="border border-slate-700 p-3 rounded"><p className="text-slate-400">{label}</p><p className="text-xl">{value}</p></div>)}
    </section>
    <section className="border border-slate-700 rounded p-4 space-y-3">
      <h2 className="font-semibold">Manual paper BUY</h2>
      <p className="text-slate-400">Use an exact NFO instrument-master symbol. Quantity, price and risk are validated by the server.</p>
      <div className="flex flex-wrap gap-2">
        <input aria-label="NFO symbol" className="bg-slate-900 border border-slate-600 p-2" placeholder="NFO:tradingsymbol" value={symbol} disabled={!!pending || busy} onChange={e=>setSymbol(e.target.value)}/>
        <input aria-label="Lots" className="bg-slate-900 border border-slate-600 p-2 w-24" type="number" min="1" step="1" value={lots} disabled={!!pending || busy} onChange={e=>setLots(e.target.value)}/>
        <button className={btn} disabled={!ready || !valid || busy || !!pending} onClick={enter}>Paper BUY</button>
        {pending && <button className={btn} disabled={!control || !status?.entry_enabled} onClick={()=>void command("/api/broker/paper/enter",{symbol:pending.symbol,lots:pending.lots},pending)}>Retry same request</button>}
      </div>
      {pending && <p className="text-amber-400">Pending request: {pending.key}. A retry can execute if the original request never committed.</p>}
      <div className="flex flex-wrap gap-2">
        <button className={btn} disabled={!control} onClick={()=>{if(window.confirm("Halt paper trading and request exits?")) void command("/api/broker/kill",{});}}>Kill switch</button>
        <button className={btn} disabled={!control || !status?.persistence_ready} onClick={()=>{if(window.confirm("Resume paper trading after reviewing recovered positions?")) void command("/api/broker/resume",{});}}>Resume</button>
        <button className={btn} disabled={!control} onClick={async()=>{try{setMessage(JSON.stringify(await fetchJSON("/api/broker/reconcile")));}catch{setMessage("Reconciliation unavailable");}}}>Reconcile</button>
      </div>
      <p role="status" className="break-all text-slate-300">{message}</p>
    </section>
    <section className="overflow-x-auto"><h2 className="font-semibold mb-2">Open positions</h2>
      <table className="w-full text-left"><thead><tr>{["Symbol","Qty","Entry","Last mark","SL","Target","Gross P&L","Action"].map(h=><th key={h} className="p-2">{h}</th>)}</tr></thead>
        <tbody>{status?.open_positions.map(p=><tr key={p.order_id} className="border-t border-slate-700"><td className="p-2">{p.symbol}</td><td>{p.quantity}</td><td>{money(p.entry_price)}</td><td>{money(p.current_price)}</td><td>{money(p.sl_price)}</td><td>{money(p.target_price)}</td><td>{money(p.pnl)}</td><td><button className={btn} disabled={!control || !status.persistence_ready} onClick={()=>{if(window.confirm("Exit this simulated position at a fresh bid?")) void command("/api/broker/exit",{order_id:p.order_id});}}>Exit</button></td></tr>)}</tbody>
      </table>
      {!status?.open_positions.length && <p className="text-slate-400">No open positions reported.</p>}
    </section>
    <section className="overflow-x-auto"><h2 className="font-semibold mb-2">Closed positions</h2>
      <table className="w-full text-left"><thead><tr>{["Symbol","Entry","Exit","Gross P&L","Reason"].map(h=><th key={h} className="p-2">{h}</th>)}</tr></thead>
        <tbody>{status?.closed_positions.map(p=><tr key={p.order_id} className="border-t border-slate-700"><td className="p-2">{p.symbol}</td><td>{money(p.entry_price)}</td><td>{money(p.exit_price)}</td><td>{money(p.pnl)}</td><td>{p.exit_reason}</td></tr>)}</tbody>
      </table>
    </section>
  </main>;
}
