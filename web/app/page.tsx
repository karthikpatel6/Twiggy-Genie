"use client";

import { FormEvent, useEffect, useRef, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
type Message = { role: "user" | "assistant"; text: string };
type Cart = { items: { dish_id: string; name: string; quantity: number; unit_price: number; line_total: number }[]; total: number };
type Preview = { confirmation_id: string; expires_in_seconds: number; requires_extra_confirmation: boolean; cart: Cart };

export default function Home() {
  const [token, setToken] = useState("");
  const [mode, setMode] = useState<"login" | "signup">("signup");
  const [email, setEmail] = useState(""); const [password, setPassword] = useState("");
  const [diet, setDiet] = useState("veg"); const [city, setCity] = useState("Bengaluru");
  const [address, setAddress] = useState("");
  const [allergens, setAllergens] = useState(""); const [budget, setBudget] = useState("500");
  const [messages, setMessages] = useState<Message[]>([]); const [input, setInput] = useState("");
  const [tools, setTools] = useState<{ name: string; args: unknown }[]>([]); const [cart, setCart] = useState<Cart | null>(null);
  const [busy, setBusy] = useState(false); const [error, setError] = useState(""); const [conversationId, setConversationId] = useState("");
  const [profileOpen, setProfileOpen] = useState(false); const [preview, setPreview] = useState<Preview | null>(null);
  const thread = useRef<HTMLDivElement>(null);
  useEffect(() => { const saved = localStorage.getItem("twiggy-token"); if (saved) setToken(saved); }, []);
  useEffect(() => { thread.current?.scrollTo({ top: thread.current.scrollHeight, behavior: "smooth" }); }, [messages]);

  async function auth(event: FormEvent) {
    event.preventDefault(); setError("");
    try {
      const response = await fetch(`${API}/api/auth/${mode}`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password, diet, city, allergens: allergens.split(",").map(x => x.trim()).filter(Boolean), budget: Number(budget) }) });
      const data = await response.json(); if (!response.ok) throw new Error(data.detail || "Could not sign in");
      setToken(data.token); localStorage.setItem("twiggy-token", data.token);
    } catch (e) { setError(e instanceof Error ? e.message : "Request failed"); }
  }

  async function refreshCart() {
    const response = await fetch(`${API}/api/cart`, { headers: { Authorization: `Bearer ${token}` } });
    if (response.ok) setCart(await response.json());
  }
  async function refreshProfile() {
    const response = await fetch(`${API}/api/profile`, { headers: { Authorization: `Bearer ${token}` } });
    if (response.ok) { const profile = await response.json(); setDiet(profile.diet); setCity(profile.city); setAddress(profile.address || ""); setAllergens((profile.allergens || []).join(", ")); setBudget(String(profile.default_budget ?? 500)); }
  }
  async function saveProfile(event: FormEvent) {
    event.preventDefault(); setError("");
    try {
      const response = await fetch(`${API}/api/profile`, { method: "PATCH", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ diet, city, allergens: allergens.split(",").map(x => x.trim()).filter(Boolean), budget: Number(budget) }) });
      if (!response.ok) throw new Error("Could not save profile");
      const addressResponse = await fetch(`${API}/api/profile/address`, { method: "PUT", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ address, latitude: null, longitude: null }) });
      if (!addressResponse.ok) throw new Error("Profile saved, but the delivery address could not be saved");
      setProfileOpen(false); await refreshCart();
    } catch (e) { setError(e instanceof Error ? e.message : "Request failed"); }
  }
  async function previewOrder() {
    setError("");
    try {
      const response = await fetch(`${API}/api/orders/preview`, { method: "POST", headers: { Authorization: `Bearer ${token}` } });
      const data = await response.json(); if (!response.ok) throw new Error(data.detail?.message || data.detail || "Could not preview order");
      setPreview(data);
    } catch (e) { setError(e instanceof Error ? e.message : "Request failed"); }
  }
  async function placeOrder() {
    if (!preview) return;
    setError("");
    try {
      const response = await fetch(`${API}/api/orders`, { method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ confirmation_id: preview.confirmation_id, explicit_high_value_confirmation: preview.requires_extra_confirmation }) });
      const data = await response.json(); if (!response.ok) throw new Error(data.detail?.message || data.detail || "Could not place order");
      setPreview(null); setMessages(prev => [...prev, { role: "assistant", text: `Order ${data.order_id} placed. Total: ₹${data.total}.`}]); await refreshCart();
    } catch (e) { setError(e instanceof Error ? e.message : "Request failed"); }
  }
  useEffect(() => { if (token) { void refreshCart(); void refreshProfile(); } }, [token]);

  async function send(event: FormEvent) {
    event.preventDefault(); if (!input.trim() || busy) return;
    const text = input.trim(); setInput(""); setError(""); setBusy(true); setTools([]);
    setMessages(prev => [...prev, { role: "user", text }, { role: "assistant", text: "" }]);
    try {
      const response = await fetch(`${API}/api/chat/stream`, { method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ message: text, conversation_id: conversationId || undefined }) });
      if (!response.ok || !response.body) throw new Error((await response.json()).detail || "Genie is unavailable");
      const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer = "";
      while (true) {
        const { value, done } = await reader.read(); if (done) break; buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split("\n\n"); buffer = chunks.pop() || "";
        for (const chunk of chunks) {
          const type = chunk.match(/^event: (.+)$/m)?.[1]; const raw = chunk.match(/^data: (.+)$/m)?.[1]; if (!type || !raw) continue;
          const data = JSON.parse(raw);
          if (type === "tool") setTools(prev => [...prev, data]);
          if (type === "token") setMessages(prev => prev.map((m, i) => i === prev.length - 1 ? { ...m, text: m.text + data.text } : m));
          if (type === "done") setConversationId(data.conversation_id);
          if (type === "error") throw new Error(data.message || "Genie stream failed");
        }
      }
      await refreshCart();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
      setMessages(prev => prev.slice(0, -1));
      // Tool calls can finish before the model fails to produce its final reply.
      // Refresh so a successful cart mutation is still visible after a stream error.
      try { await refreshCart(); } catch { /* Keep the original chat error visible. */ }
    }
    finally { setBusy(false); }
  }

  function logout() { setToken(""); localStorage.removeItem("twiggy-token"); setMessages([]); setConversationId(""); }
  if (!token) return <main className="min-h-screen grid place-items-center p-5"><form className="panel w-full max-w-md p-8 space-y-4" onSubmit={auth}>
    <div className="text-sm font-bold tracking-[.22em] text-[#386641]">TWIGGY · GENIE</div><h1 className="text-3xl font-semibold">Good food, thoughtfully ordered.</h1>
    <div className="flex gap-2">{["signup","login"].map(x=><button type="button" key={x} onClick={()=>setMode(x as "signup"|"login")} className={`rounded-full px-4 py-2 capitalize ${mode===x?"bg-[#386641] text-white":"bg-[#eef1e9]"}`}>{x}</button>)}</div>
    <input required type="email" placeholder="Email" value={email} onChange={e=>setEmail(e.target.value)} className="w-full rounded-xl border p-3"/>
    <input required minLength={mode==="signup"?10:1} type="password" placeholder="Password" value={password} onChange={e=>setPassword(e.target.value)} className="w-full rounded-xl border p-3"/>
    {mode==="signup"&&<><div className="grid grid-cols-2 gap-3"><select value={diet} onChange={e=>setDiet(e.target.value)} className="rounded-xl border p-3">{["veg","eggetarian","nonveg","jain"].map(x=><option key={x}>{x}</option>)}</select><select value={city} onChange={e=>setCity(e.target.value)} className="rounded-xl border p-3">{["Bengaluru","Mumbai","Delhi","Hyderabad","Chennai","Pune"].map(x=><option key={x}>{x}</option>)}</select></div><input placeholder="Allergens, comma separated" value={allergens} onChange={e=>setAllergens(e.target.value)} className="w-full rounded-xl border p-3"/><input type="number" min="0" placeholder="Budget ₹" value={budget} onChange={e=>setBudget(e.target.value)} className="w-full rounded-xl border p-3"/></>}
    {error&&<p className="text-sm text-red-700">{error}</p>}<button className="w-full rounded-xl bg-[#386641] p-3 font-semibold text-white">{mode==="signup"?"Create account":"Log in"}</button>
  </form></main>;

  return <main className="mx-auto min-h-screen max-w-7xl p-4 md:p-8"><header className="mb-6 flex items-center justify-between"><div><div className="text-xs font-bold tracking-[.22em] text-[#386641]">TWIGGY · GENIE</div><h1 className="mt-1 text-2xl font-semibold">What sounds good?</h1></div><div className="flex gap-2"><button onClick={()=>setProfileOpen(v=>!v)} className="rounded-full border bg-white px-4 py-2 text-sm">Profile</button><button onClick={logout} className="rounded-full border bg-white px-4 py-2 text-sm">Log out</button></div></header>
    {profileOpen&&<form onSubmit={saveProfile} className="panel mb-5 grid gap-3 p-5 sm:grid-cols-2 lg:grid-cols-6"><select value={diet} onChange={e=>setDiet(e.target.value)} className="rounded-xl border p-3">{["veg","eggetarian","nonveg","jain"].map(x=><option key={x}>{x}</option>)}</select><select value={city} onChange={e=>setCity(e.target.value)} className="rounded-xl border p-3">{["Bengaluru","Mumbai","Delhi","Hyderabad","Chennai","Pune"].map(x=><option key={x}>{x}</option>)}</select><input placeholder="Allergens, comma separated" value={allergens} onChange={e=>setAllergens(e.target.value)} className="rounded-xl border p-3"/><input type="number" min="0" value={budget} onChange={e=>setBudget(e.target.value)} className="rounded-xl border p-3"/><input placeholder="Delivery address" value={address} onChange={e=>setAddress(e.target.value)} className="rounded-xl border p-3"/><button className="rounded-xl bg-[#386641] p-3 font-semibold text-white">Save profile</button></form>}
    <div className="grid gap-5 lg:grid-cols-[1fr_350px]"><section className="panel flex min-h-[75vh] flex-col overflow-hidden"><div ref={thread} className="flex-1 space-y-4 overflow-y-auto p-5">{messages.length===0&&<div className="max-w-lg rounded-2xl bg-[#eef1e9] p-4 text-sm">Tell me what you’re craving. I’ll check your dietary preferences and show you the cart before placing an order.</div>}{messages.map((m,i)=><div key={i} className={`max-w-[85%] whitespace-pre-wrap rounded-2xl p-4 ${m.role==="user"?"ml-auto bg-[#386641] text-white":"bg-[#f1f2ed]"}`}><span>{m.text||"Thinking…"}</span></div>)}</div>
      {tools.length>0&&<div className="border-t px-5 py-3"><div className="mb-2 text-xs font-bold uppercase tracking-wider text-gray-500">Tool activity</div><div className="flex flex-wrap gap-2">{tools.map((t,i)=><span key={i} className="max-w-full rounded-xl bg-[#eef1e9] px-3 py-2 text-xs"><span>✓ {t.name}</span>{typeof t.args==="object"&&t.args!==null&&Object.keys(t.args).length>0&&<code className="mt-1 block break-all whitespace-pre-wrap text-[10px] text-gray-600">{JSON.stringify(t.args)??""}</code>}</span>)}</div></div>}
      {error&&<div className="px-5 text-sm text-red-700">{error}</div>}<form onSubmit={send} className="flex gap-2 border-t p-4"><input value={input} onChange={e=>setInput(e.target.value)} placeholder="Try: spicy vegetarian under ₹300, no peanuts…" className="min-w-0 flex-1 rounded-xl border px-4 py-3"/><button disabled={busy} className="rounded-xl bg-[#386641] px-5 font-semibold text-white disabled:opacity-50">{busy?"…":"Send"}</button></form></section>
      <aside className="panel h-fit p-5"><div className="flex items-center justify-between"><h2 className="text-lg font-semibold">Your cart</h2><button onClick={()=>void refreshCart()} className="text-sm text-[#386641]">Refresh</button></div>{!cart?.items.length?<p className="mt-5 text-sm text-gray-500">Your cart is empty. Ask Genie to find something you’ll love.</p>:<><div className="mt-4 space-y-3">{cart.items.map(item=><div key={item.dish_id} className="flex justify-between gap-3 text-sm"><div><div className="font-medium">{item.name}</div><div className="text-gray-500">{item.quantity} × ₹{item.unit_price}</div></div><div>₹{item.line_total}</div></div>)}</div><div className="mt-4 flex justify-between border-t pt-4 font-semibold"><span>Total</span><span>₹{cart.total}</span></div><button onClick={()=>void previewOrder()} className="mt-4 w-full rounded-xl bg-[#386641] p-3 font-semibold text-white">Review order</button></>}</aside></div>
    {preview&&<div className="fixed inset-0 z-20 grid place-items-center bg-black/40 p-4"><section role="dialog" aria-modal="true" aria-labelledby="preview-title" className="panel w-full max-w-lg p-6"><h2 id="preview-title" className="text-xl font-semibold">Review your order</h2><p className="mt-2 text-sm text-gray-600">Check the items and total before placing your order.</p><div className="mt-4 space-y-2">{preview.cart.items.map(item=><div key={item.dish_id} className="flex justify-between text-sm"><span>{item.quantity} × {item.name}</span><span>₹{item.line_total}</span></div>)}</div><div className="mt-4 border-t pt-3 font-semibold">Total: ₹{preview.cart.total}</div>{preview.requires_extra_confirmation&&<p className="mt-3 rounded-xl bg-amber-50 p-3 text-sm">This order is above ₹2,000. Pressing “Place order” is your explicit confirmation.</p>}<div className="mt-5 flex justify-end gap-2"><button onClick={()=>setPreview(null)} className="rounded-xl border px-4 py-2">Keep editing</button><button onClick={()=>void placeOrder()} className="rounded-xl bg-[#386641] px-4 py-2 font-semibold text-white">Place order</button></div></section></div>}
  </main>;
}
