import React, { useEffect, useRef, useState } from "react";

const APP_BASE = window.location.pathname.replace(/\/index\.html$/, "").replace(/\/+$/, "");

// Paleta ANSI padrao do PuTTY (manter sincronizada com backend/app/screen_render.py)
const VGA_PALETTE = [
  "#000000", "#0000BB", "#00BB00", "#00BBBB",
  "#BB0000", "#BB00BB", "#BBBB00", "#BBBBBB",
  "#555555", "#5555FF", "#55FF55", "#55FFFF",
  "#FF5555", "#FF55FF", "#FFFF55", "#FFFFFF"
];

function PuttyScreen({ rle }) {
  const lines = rle?.lines || [];
  if (lines.length === 0) {
    return <div className="bg-slate-950 border border-slate-700 rounded-lg p-3 text-xs text-slate-400">Captura colorida vazia.</div>;
  }
  return (
    <div role="region" aria-label="Captura de tela do terminal PuTTY" className="rounded-lg overflow-hidden border border-slate-600 shadow-lg">
      <div className="bg-slate-800 border-b border-slate-700 px-3 py-1.5 flex items-center gap-2 text-[11px] text-slate-300 font-mono">
        <span className="w-2.5 h-2.5 rounded-full bg-rose-400 inline-block" />
        <span className="w-2.5 h-2.5 rounded-full bg-amber-300 inline-block" />
        <span className="w-2.5 h-2.5 rounded-full bg-emerald-400 inline-block" />
        <span className="ml-2">MeLinux — Terminal {rle?.cols || 80}×{rle?.rows || lines.length} (PuTTY)</span>
      </div>
      <div className="bg-[#0000BB] p-2 overflow-x-auto font-mono text-[12px] leading-[1.15] whitespace-pre select-text">
        {lines.map((runs, rIdx) => (
          <div key={rIdx} className="min-h-[1.15em]">
            {(runs || []).map((run, cIdx) => {
              const rawAttr = Number(run?.[0]);
              const attr = Number.isFinite(rawAttr) ? (rawAttr & 0xff) : 7;
              const fg = VGA_PALETTE[attr & 0x0f] || "#FFFFFF";
              const bg = VGA_PALETTE[(attr >> 4) & 0x0f] || "#0000BB";
              return (
                <span key={cIdx} style={{ color: fg, backgroundColor: bg }}>
                  {String(run?.[1] ?? "")}
                </span>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

function fmtCnpj(v = "") {
  const d = v.replace(/\D/g, "").slice(0, 14);
  if (d.length !== 14) return v;
  return `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8, 12)}-${d.slice(12)}`;
}

async function api(path, opts = {}) {
  const url = path.startsWith("/") ? `${APP_BASE}${path}` : path;
  const res = await fetch(url, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export default function App() {
  const [auth, setAuth] = useState({ checked: false, user: null, githubConfigured: false });
  const [loginForm, setLoginForm] = useState({ username: "admin", password: "" });
  const [loginErr, setLoginErr] = useState("");
  const [tab, setTab] = useState("clients");

  const [clients, setClients] = useState([]);
  const [logs, setLogs] = useState([]);
  const [releases, setReleases] = useState([]);
  const [incidents, setIncidents] = useState([]);
  const [incidentStats, setIncidentStats] = useState({ total: 0, open_count: 0, open_crashes: 0, closed_count: 0, ignored_count: 0, total_occurrences: 0 });
  const [incFilterStatus, setIncFilterStatus] = useState("all");
  const [incFilterSev, setIncFilterSev] = useState("all");
  const [selectedIncident, setSelectedIncident] = useState(null);
  const [selectedEvents, setSelectedEvents] = useState([]);
  const [incBusy, setIncBusy] = useState(false);
  const [fixedVerInput, setFixedVerInput] = useState("");
  const [screenViewMode, setScreenViewMode] = useState("putty");
  const [toastType, setToastType] = useState("ok");
  const [search, setSearch] = useState("");
  const [toast, setToast] = useState("");
  const [loading, setLoading] = useState(false);
  const toastTimer = useRef(null);

  const [newClient, setNewClient] = useState({
    cnpj: "",
    razao_social: "",
    nome_fantasia: "",
    municipio: "",
    uf: "",
    situacao_receita: "",
    notes: ""
  });

  const showToast = (msg, type = "ok") => {
    setToastType(type);
    setToast(msg);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(""), 3500);
  };

  const handleApiError = (err) => {
    if (err && err.status === 401) {
      setAuth({ checked: true, user: null, githubConfigured: false });
      showToast("Sessão expirada. Faça login novamente.", "err");
      return;
    }
    showToast(`Erro: ${err?.message || "falha na requisição"}`, "err");
  };

  const checkSession = async () => {
    try {
      const me = await api("/api/admin/me");
      setAuth({ checked: true, user: me.username, githubConfigured: me.github_configured });
    } catch {
      setAuth({ checked: true, user: null, githubConfigured: false });
    }
  };

  const loadAll = async (forceReleases = false) => {
    setLoading(true);
    try {
      const [c, l, r, inc] = await Promise.all([
        api("/api/admin/clients"),
        api("/api/admin/logs?limit=100"),
        api(`/api/admin/releases${forceReleases ? "?force=true" : ""}`),
        api("/api/admin/incidents?limit=100")
      ]);
      setClients(c.clients || []);
      setLogs(l.logs || []);
      setReleases(r.releases || []);
      setIncidents(inc.incidents || []);
      setIncidentStats(inc.stats || { total: 0, open_count: 0, open_crashes: 0 });
    } catch (e) {
      handleApiError(e);
    } finally {
      setLoading(false);
    }
  };

  const loadIncidentsOnly = async () => {
    try {
      const inc = await api("/api/admin/incidents?limit=100");
      setIncidents(inc.incidents || []);
      setIncidentStats(inc.stats || { total: 0, open_count: 0, open_crashes: 0, closed_count: 0, ignored_count: 0, total_occurrences: 0 });
    } catch (e) {
      handleApiError(e);
    }
  };

  const openIncidentDetail = async (inc) => {
    setIncBusy(true);
    try {
      const d = await api(`/api/admin/incidents/${inc.id}`);
      setSelectedIncident(d.incident);
      setSelectedEvents(d.events || []);
      setScreenViewMode(d.incident?.last_screen_rle ? "putty" : "text");
      setFixedVerInput(d.incident?.fixed_in_version || d.incident?.last_version || "");
    } catch (e) {
      handleApiError(e);
    } finally {
      setIncBusy(false);
    }
  };

  const statusLabel = (st) => (st === "open" ? "Aberto" : st === "closed" ? "Fechado" : st === "ignored" ? "Ignorado" : st);

  const updateIncidentStatusAction = async (incId, status, fixedVersion = "") => {
    if (status === "ignored" && !confirm("Ignorar este incidente? Novas ocorrências serão silenciadas no GitHub.")) return;
    setIncBusy(true);
    try {
      const d = await api(`/api/admin/incidents/${incId}`, {
        method: "PATCH",
        body: JSON.stringify({ status, fixed_in_version: fixedVersion })
      });
      showToast(`Incidente marcado como ${statusLabel(status)}.`);
      setSelectedIncident((prev) => (prev && prev.id === incId ? { ...prev, ...d.incident } : prev));
      await loadIncidentsOnly();
    } catch (e) {
      handleApiError(e);
    } finally {
      setIncBusy(false);
    }
  };

  const syncIncidentGithub = async (incId) => {
    setIncBusy(true);
    try {
      const d = await api(`/api/admin/incidents/${incId}/github-issue`, { method: "POST" });
      showToast(d.github_issue_number ? `Issue #${d.github_issue_number} (${d.action})` : `Status: ${d.action}`);
      await loadIncidentsOnly();
      if (selectedIncident && selectedIncident.id === incId) {
        const ref = await api(`/api/admin/incidents/${incId}`);
        setSelectedIncident(ref.incident);
        setSelectedEvents(ref.events || []);
      }
    } catch (e) {
      handleApiError(e);
    } finally {
      setIncBusy(false);
    }
  };

  useEffect(() => {
    if (!selectedIncident) return undefined;
    const onKey = (ev) => {
      if (ev.key === "Escape") setSelectedIncident(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedIncident]);

  useEffect(() => {
    checkSession();
  }, []);

  useEffect(() => {
    if (auth.user) loadAll();
  }, [auth.user]);

  const handleLogin = async (e) => {
    e.preventDefault();
    setLoginErr("");
    try {
      await api("/api/admin/login", { method: "POST", body: JSON.stringify(loginForm) });
      setLoginForm((prev) => ({ ...prev, password: "" }));
      await checkSession();
    } catch (err) {
      setLoginErr(err.message);
    }
  };

  const handleLogout = async () => {
    try {
      await api("/api/admin/logout", { method: "POST" });
    } catch {
      // ignora erro de rede ao encerrar sessao local
    } finally {
      setAuth({ checked: true, user: null, githubConfigured: false });
    }
  };

  const handleLookupReceita = async () => {
    const clean = newClient.cnpj.replace(/\D/g, "");
    if (clean.length !== 14) return showToast("Informe um CNPJ com 14 dígitos.");
    try {
      const d = await api(`/api/admin/receita/${clean}`);
      setNewClient((prev) => ({
        ...prev,
        cnpj: clean,
        razao_social: d.razao_social || prev.razao_social,
        nome_fantasia: d.nome_fantasia || prev.nome_fantasia,
        municipio: d.municipio || prev.municipio,
        uf: d.uf || prev.uf,
        situacao_receita: d.situacao_receita || prev.situacao_receita
      }));
      showToast(`Dados carregados (${d.fonte || "Receita"})!`);
    } catch (err) {
      handleApiError(err);
    }
  };

  const handleCreateClient = async (e) => {
    e.preventDefault();
    try {
      await api("/api/admin/clients", {
        method: "POST",
        body: JSON.stringify({
          ...newClient,
          uf: newClient.uf.trim().toUpperCase().slice(0, 2),
          ativo: true,
          consultar_receita: true
        })
      });
      setNewClient({
        cnpj: "",
        razao_social: "",
        nome_fantasia: "",
        municipio: "",
        uf: "",
        situacao_receita: "",
        notes: ""
      });
      showToast("Cliente cadastrado com sucesso!");
      loadAll();
    } catch (err) {
      handleApiError(err);
    }
  };

  const toggleStatus = async (c) => {
    try {
      await api(`/api/admin/clients/${c.id}/status`, {
        method: "PATCH",
        body: JSON.stringify({ ativo: !c.ativo })
      });
      showToast(c.ativo ? "Acesso bloqueado." : "Acesso liberado.");
      loadAll();
    } catch (err) {
      handleApiError(err);
    }
  };

  const rotateKey = async (c) => {
    if (!confirm(`Gerar nova chave para ${c.razao_social || c.cnpj}? A chave antiga deixará de funcionar.`)) return;
    try {
      await api(`/api/admin/clients/${c.id}/rotate-key`, { method: "POST" });
      showToast("Nova chave gerada!");
      loadAll();
    } catch (err) {
      handleApiError(err);
    }
  };

  const removeClient = async (c) => {
    if (!confirm(`Remover cliente ${c.razao_social || c.cnpj}?`)) return;
    try {
      await api(`/api/admin/clients/${c.id}`, { method: "DELETE" });
      showToast("Cliente removido.");
      loadAll();
    } catch (err) {
      handleApiError(err);
    }
  };

  const handlePruneCache = async () => {
    try {
      const res = await api("/api/admin/cache/prune", { method: "POST" });
      showToast(`Cache limpo (${res.removed} asset(s) antigos removidos).`);
    } catch (err) {
      handleApiError(err);
    }
  };

  const copyText = (txt, label) => {
    navigator.clipboard.writeText(txt);
    showToast(`${label} copiado!`);
  };

  if (!auth.checked) {
    return <div className="min-h-screen flex items-center justify-center text-slate-400">Carregando...</div>;
  }

  if (!auth.user) {
    return (
      <div className="min-h-screen flex items-center justify-center p-4 bg-gradient-to-br from-slate-950 via-slate-900 to-teal-950">
        <form onSubmit={handleLogin} className="w-full max-w-sm bg-slate-900/90 border border-slate-800 rounded-2xl p-6 shadow-2xl space-y-4">
          <div className="text-center">
            <h1 className="text-xl font-bold text-teal-400">Melinux Update Proxy</h1>
            <p className="text-xs text-slate-400 mt-1">Otma Soluções • Painel Administrativo</p>
          </div>
          {loginErr && <div className="text-sm text-rose-300 bg-rose-950/60 border border-rose-800 rounded-lg px-3 py-2">{loginErr}</div>}
          <div>
            <label className="block text-xs text-slate-400 mb-1">Usuário</label>
            <input
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm focus:outline-none focus:border-teal-500"
              value={loginForm.username}
              onChange={(e) => setLoginForm({ ...loginForm, username: e.target.value })}
              required
            />
          </div>
          <div>
            <label className="block text-xs text-slate-400 mb-1">Senha</label>
            <input
              type="password"
              className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm focus:outline-none focus:border-teal-500"
              value={loginForm.password}
              onChange={(e) => setLoginForm({ ...loginForm, password: e.target.value })}
              required
            />
          </div>
          <button type="submit" className="w-full bg-teal-500 hover:bg-teal-400 text-slate-950 font-semibold rounded-lg py-2 text-sm transition">
            Entrar
          </button>
        </form>
      </div>
    );
  }

  const installCmd = `curl -fsSL ${window.location.origin}${APP_BASE}/install.sh | sudo bash`;
  const activeCount = clients.filter((c) => c.ativo).length;
  const blockedCount = clients.length - activeCount;

  const filtered = clients.filter((c) => {
    const q = search.trim().toLowerCase();
    if (!q) return true;
    const digits = q.replace(/\D/g, "");
    const matchCnpj = digits.length > 0 && (c.cnpj || "").includes(digits);
    const matchRazao = (c.razao_social || "").toLowerCase().includes(q);
    const matchFantasia = (c.nome_fantasia || "").toLowerCase().includes(q);
    const matchCidade = (c.municipio || "").toLowerCase().includes(q);
    return matchCnpj || matchRazao || matchFantasia || matchCidade;
  });

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-900/70 backdrop-blur sticky top-0 z-10">
        <div className="max-w-6xl mx-auto px-4 py-3 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-lg font-bold text-teal-400">Melinux Update Proxy</h1>
            <p className="text-xs text-slate-400">
              Espelho GitHub Privado • Token {auth.githubConfigured ? <span className="text-emerald-400">configurado</span> : <span className="text-amber-400">pendente no .env</span>}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => copyText(installCmd, "Comando de 1ª instalação")}
              className="text-xs bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3 py-1.5 rounded-lg"
            >
              Copiar 1ª Instalação
            </button>
            <button onClick={handleLogout} className="text-xs bg-rose-950/70 hover:bg-rose-900 text-rose-200 border border-rose-800 px-3 py-1.5 rounded-lg">
              Sair ({auth.user})
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-4 py-6 space-y-6">
        {toast && (
          <div className={`fixed bottom-4 right-4 font-medium text-sm px-4 py-2 rounded-lg shadow-lg z-50 ${toastType === "err" ? "bg-rose-600 text-white" : "bg-teal-500 text-slate-950"}`}>
            {toast}
          </div>
        )}

        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <div className="text-xs text-slate-400">Total de Clientes</div>
            <div className="text-2xl font-bold text-slate-100 mt-1">{clients.length}</div>
          </div>
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <div className="text-xs text-slate-400">Clientes Ativos</div>
            <div className="text-2xl font-bold text-emerald-400 mt-1">{activeCount}</div>
          </div>
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <div className="text-xs text-slate-400">Bloqueados</div>
            <div className="text-2xl font-bold text-rose-400 mt-1">{blockedCount}</div>
          </div>
          <button
            type="button"
            onClick={() => { setTab("incidents"); setIncFilterStatus("open"); }}
            className="text-left bg-slate-900 hover:border-amber-600 border border-slate-800 rounded-xl p-4 transition"
          >
            <div className="text-xs text-slate-400">Incidentes Abertos</div>
            <div className={`text-2xl font-bold mt-1 ${incidentStats.open_count > 0 ? "text-amber-400" : "text-teal-400"}`}>
              {incidentStats.open_count}
              {incidentStats.open_crashes > 0 && (
                <span className="text-xs font-normal text-rose-400 ml-2">({incidentStats.open_crashes} crash)</span>
              )}
            </div>
          </button>
        </div>

        <div className="flex flex-wrap gap-2 border-b border-slate-800 pb-3">
          {[
            ["clients", `Clientes (${clients.length})`],
            ["incidents", `Incidentes (${incidentStats.open_count})`],
            ["releases", `Releases (${releases.length})`],
            ["logs", `Auditoria (${logs.length})`]
          ].map(([id, label]) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              className={`px-4 py-2 rounded-lg text-sm font-medium transition ${
                tab === id ? "bg-teal-500 text-slate-950" : "bg-slate-900 text-slate-300 hover:bg-slate-800"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {tab === "clients" && (
          <div className="space-y-6">
            <form onSubmit={handleCreateClient} className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
              <div className="text-sm font-semibold text-slate-200">Cadastrar / Autorizar Cliente por CNPJ</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                <div className="flex gap-2">
                  <input
                    placeholder="CNPJ (14 dígitos)"
                    className="flex-1 min-w-0 rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm"
                    value={newClient.cnpj}
                    onChange={(e) => setNewClient({ ...newClient, cnpj: e.target.value })}
                    required
                  />
                  <button
                    type="button"
                    onClick={handleLookupReceita}
                    className="bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3 py-2 rounded-lg text-xs whitespace-nowrap"
                  >
                    Receita
                  </button>
                </div>
                <input
                  placeholder="Razão Social (auto se vazio)"
                  className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm"
                  value={newClient.razao_social}
                  onChange={(e) => setNewClient({ ...newClient, razao_social: e.target.value })}
                />
                <div className="flex gap-2">
                  <input
                    placeholder="Município"
                    className="flex-1 min-w-0 rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm"
                    value={newClient.municipio}
                    onChange={(e) => setNewClient({ ...newClient, municipio: e.target.value })}
                  />
                  <input
                    placeholder="UF"
                    maxLength={2}
                    className="w-16 rounded-lg bg-slate-950 border border-slate-700 px-2 py-2 text-sm uppercase text-center"
                    value={newClient.uf}
                    onChange={(e) => setNewClient({ ...newClient, uf: e.target.value.toUpperCase() })}
                  />
                </div>
                <input
                  placeholder="Observações (opcional)"
                  className="rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm"
                  value={newClient.notes}
                  onChange={(e) => setNewClient({ ...newClient, notes: e.target.value })}
                />
                <button type="submit" className="bg-teal-500 hover:bg-teal-400 text-slate-950 font-semibold rounded-lg px-4 py-2 text-sm">
                  Salvar Cliente
                </button>
              </div>
            </form>

            <div className="flex items-center justify-between gap-3">
              <input
                placeholder="Filtrar por CNPJ, razão social, fantasia ou cidade..."
                className="w-full max-w-sm rounded-lg bg-slate-900 border border-slate-800 px-3 py-2 text-sm"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <button onClick={() => loadAll()} className="text-xs bg-slate-900 hover:bg-slate-800 border border-slate-700 px-3 py-2 rounded-lg">
                {loading ? "Atualizando..." : "Recarregar"}
              </button>
            </div>

            <div className="overflow-x-auto bg-slate-900 border border-slate-800 rounded-xl">
              <table className="w-full text-sm text-left">
                <thead className="text-xs uppercase text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="px-4 py-3">Empresa / CNPJ</th>
                    <th className="px-4 py-3">Cidade</th>
                    <th className="px-4 py-3">Último Acesso</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3 text-right">Ações</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  {filtered.map((c) => (
                    <tr key={c.id} className="hover:bg-slate-800/40">
                      <td className="px-4 py-3">
                        <div className="font-medium text-slate-100">{c.razao_social || "Sem razão social"}</div>
                        <div className="text-xs text-slate-400 font-mono">{fmtCnpj(c.cnpj)}</div>
                        {c.notes && <div className="text-[11px] text-slate-500 mt-0.5">{c.notes}</div>}
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-300">
                        {c.municipio ? `${c.municipio}${c.uf ? "/" + c.uf : ""}` : "-"}
                        {c.situacao_receita && <div className="text-[11px] text-slate-500">{c.situacao_receita}</div>}
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-300">
                        <div>{c.last_version || "-"}</div>
                        <div className="text-[11px] text-slate-500">{c.last_seen_at || "Nunca acessou"}</div>
                      </td>
                      <td className="px-4 py-3">
                        <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${c.ativo ? "bg-emerald-950 text-emerald-300 border border-emerald-800" : "bg-rose-950 text-rose-300 border border-rose-800"}`}>
                          {c.ativo ? "Ativo" : "Bloqueado"}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-right space-x-2 whitespace-nowrap">
                        <button onClick={() => copyText(c.api_key, "Chave")} className="text-xs bg-slate-800 hover:bg-slate-700 px-2.5 py-1 rounded">
                          Chave
                        </button>
                        <button onClick={() => toggleStatus(c)} className="text-xs bg-slate-800 hover:bg-slate-700 px-2.5 py-1 rounded">
                          {c.ativo ? "Bloquear" : "Liberar"}
                        </button>
                        <button onClick={() => rotateKey(c)} className="text-xs bg-slate-800 hover:bg-slate-700 px-2.5 py-1 rounded">
                          Girar
                        </button>
                        <button onClick={() => removeClient(c)} className="text-xs bg-rose-950 hover:bg-rose-900 text-rose-200 px-2.5 py-1 rounded">
                          Excluir
                        </button>
                      </td>
                    </tr>
                  ))}
                  {filtered.length === 0 && (
                    <tr>
                      <td colSpan={5} className="px-4 py-8 text-center text-slate-500">
                        Nenhum cliente encontrado.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === "releases" && (
          <div className="space-y-4">
            <div className="flex justify-end gap-2">
              <button onClick={handlePruneCache} className="text-xs bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3 py-2 rounded-lg">
                Limpar cache antigo
              </button>
              <button onClick={() => loadAll(true)} className="text-xs bg-teal-500 hover:bg-teal-400 text-slate-950 font-semibold px-3 py-2 rounded-lg">
                Forçar atualização do GitHub
              </button>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              {releases.map((item) => (
                <div key={item.repo} className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-teal-400">{item.repo}</span>
                    {item.ok ? (
                      <span className="text-xs bg-emerald-950 text-emerald-300 border border-emerald-800 px-2 py-0.5 rounded-full">
                        {item.release.tag_name}
                      </span>
                    ) : (
                      <span className="text-xs bg-amber-950 text-amber-300 border border-amber-800 px-2 py-0.5 rounded-full">Indisponível</span>
                    )}
                  </div>
                  {item.ok ? (
                    <ul className="text-xs text-slate-300 space-y-1 pt-2 border-t border-slate-800">
                      {(item.release.assets || []).map((a) => (
                        <li key={a.id} className="flex justify-between gap-2">
                          <span className="truncate font-mono">{a.name}</span>
                          <span className="text-slate-500 whitespace-nowrap">{(a.size / 1024 / 1024).toFixed(1)} MB</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-xs text-slate-400">{item.error}</p>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {tab === "incidents" && (() => {
          const filteredIncidents = incidents.filter(
            (i) => (incFilterStatus === "all" || i.status === incFilterStatus) && (incFilterSev === "all" || i.severity === incFilterSev)
          );
          return (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              {[
                ["all", `Todos (${incidentStats.total || incidents.length})`],
                ["open", `Abertos (${incidentStats.open_count || 0})`],
                ["closed", `Fechados (${incidentStats.closed_count || 0})`],
                ["ignored", `Ignorados (${incidentStats.ignored_count || 0})`]
              ].map(([st, lbl]) => (
                <button
                  key={st}
                  onClick={() => setIncFilterStatus(st)}
                  className={`text-xs px-3 py-1.5 rounded-lg border ${
                    incFilterStatus === st
                      ? "bg-teal-500 text-slate-950 border-teal-500 font-semibold"
                      : "bg-slate-900 text-slate-300 border-slate-700 hover:bg-slate-800"
                  }`}
                >
                  {lbl}
                </button>
              ))}
              <select
                value={incFilterSev}
                onChange={(e) => setIncFilterSev(e.target.value)}
                className="text-xs bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-200 ml-auto"
              >
                <option value="all">Todas severidades</option>
                <option value="crash">Crash</option>
                <option value="error">Erro</option>
              </select>
              <button
                onClick={loadIncidentsOnly}
                className="text-xs bg-slate-800 hover:bg-slate-700 border border-slate-700 px-3 py-1.5 rounded-lg"
              >
                Recarregar
              </button>
            </div>

            <div className="overflow-x-auto bg-slate-900 border border-slate-800 rounded-xl">
              <table className="w-full text-xs text-left">
                <thead className="uppercase text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="px-4 py-3">Tipo</th>
                    <th className="px-4 py-3">Incidente</th>
                    <th className="px-4 py-3">Módulo</th>
                    <th className="px-4 py-3">Versão</th>
                    <th className="px-4 py-3">Ocorr.</th>
                    <th className="px-4 py-3">GitHub</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3 text-right">Ações</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  {filteredIncidents.map((inc) => (
                    <tr key={inc.id} className="hover:bg-slate-800/40">
                      <td className="px-4 py-2.5">
                        <span className={`px-2 py-0.5 rounded-full border ${inc.event_type === "user_report" ? "bg-indigo-950 text-indigo-300 border-indigo-800" : inc.severity === "crash" ? "bg-rose-950 text-rose-300 border-rose-800" : "bg-amber-950 text-amber-300 border-amber-800"}`}>
                          {inc.event_type === "user_report" ? "Relato" : inc.severity === "crash" ? "Crash" : "Erro"}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 max-w-md">
                        <button onClick={() => openIncidentDetail(inc)} className="text-left hover:text-teal-300 font-medium truncate block w-full">
                          {inc.title}
                        </button>
                        <div className="text-[11px] text-slate-500 font-mono">
                          {inc.last_razao_social || fmtCnpj(inc.last_cnpj)} • {inc.last_seen_at}
                        </div>
                      </td>
                      <td className="px-4 py-2.5 font-mono text-teal-400">{inc.module}</td>
                      <td className="px-4 py-2.5 font-mono">{inc.last_version || "-"}</td>
                      <td className="px-4 py-2.5 font-mono">{inc.occurrences} <span className="text-slate-500">({inc.clients_count} cli)</span></td>
                      <td className="px-4 py-2.5">
                        {inc.github_issue_number ? (
                          <a href={inc.github_issue_url} target="_blank" rel="noopener noreferrer" className="text-teal-400 hover:underline font-mono">
                            #{inc.github_issue_number}
                          </a>
                        ) : (
                          <button disabled={incBusy} onClick={() => syncIncidentGithub(inc.id)} className="text-[11px] bg-slate-800 hover:bg-slate-700 disabled:opacity-50 border border-slate-700 px-2 py-0.5 rounded">
                            Abrir Issue
                          </button>
                        )}
                      </td>
                      <td className="px-4 py-2.5">
                        <span className={`px-2 py-0.5 rounded-full border ${
                          inc.status === "open" ? "bg-amber-950 text-amber-300 border-amber-800" :
                          inc.status === "closed" ? "bg-emerald-950 text-emerald-300 border-emerald-800" :
                          "bg-slate-950 text-slate-500 border-slate-800"
                        }`}>
                          {statusLabel(inc.status)}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 text-right whitespace-nowrap space-x-1">
                        <button disabled={incBusy} onClick={() => openIncidentDetail(inc)} className="text-[11px] bg-slate-800 hover:bg-slate-700 disabled:opacity-50 px-2 py-1 rounded">
                          Detalhes
                        </button>
                      </td>
                    </tr>
                  ))}
                  {filteredIncidents.length === 0 && (
                    <tr>
                      <td colSpan={8} className="px-4 py-8 text-center text-slate-500">
                        {incidents.length === 0 ? "Nenhum incidente reportado até o momento." : "Nenhum incidente encontrado para os filtros selecionados."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
          );
        })()}

        {tab === "logs" && (
          <div className="overflow-x-auto bg-slate-900 border border-slate-800 rounded-xl">
            <table className="w-full text-xs text-left">
              <thead className="uppercase text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="px-4 py-3">Data (UTC)</th>
                  <th className="px-4 py-3">CNPJ</th>
                  <th className="px-4 py-3">Repo</th>
                  <th className="px-4 py-3">Ação</th>
                  <th className="px-4 py-3">Tag / Asset</th>
                  <th className="px-4 py-3">IP</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {logs.map((l) => (
                  <tr key={l.id}>
                    <td className="px-4 py-2.5 text-slate-400 font-mono">{l.created_at}</td>
                    <td className="px-4 py-2.5 font-mono">{fmtCnpj(l.cnpj)}</td>
                    <td className="px-4 py-2.5 text-teal-400">{l.repo}</td>
                    <td className="px-4 py-2.5">{l.action}</td>
                    <td className="px-4 py-2.5 font-mono">{l.tag || l.asset || "-"}</td>
                    <td className="px-4 py-2.5 text-slate-400 font-mono">{l.ip || "-"}</td>
                  </tr>
                ))}
                {logs.length === 0 && (
                  <tr>
                    <td colSpan={6} className="px-4 py-8 text-center text-slate-500">
                      Nenhum acesso registrado ainda.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </main>

      {selectedIncident && (
        <div
          className="fixed inset-0 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4 z-50"
          role="dialog"
          aria-modal="true"
          aria-labelledby="incident-modal-title"
          onClick={() => setSelectedIncident(null)}
        >
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-4xl w-full max-h-[90vh] flex flex-col overflow-hidden" onClick={(e) => e.stopPropagation()}>
            <div className="p-5 border-b border-slate-800 space-y-3 shrink-0">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <h2 id="incident-modal-title" className="text-base font-bold text-teal-400">{selectedIncident.title}</h2>
                  <p className="text-xs text-slate-400 font-mono mt-1">
                    fp={selectedIncident.fingerprint} • {selectedIncident.module} • {statusLabel(selectedIncident.status)} • v{selectedIncident.first_version || "?"}→v{selectedIncident.last_version || "?"} • {selectedIncident.occurrences} ocorrências em {selectedIncident.clients_count} cliente(s)
                  </p>
                </div>
                <button onClick={() => setSelectedIncident(null)} className="text-slate-400 hover:text-white text-sm px-2 py-1">Fechar (Esc)</button>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {selectedIncident.github_issue_number ? (
                  <a href={selectedIncident.github_issue_url} target="_blank" rel="noopener noreferrer" className="text-xs bg-teal-500 text-slate-950 font-semibold px-3 py-1.5 rounded-lg">
                    Ver Issue #{selectedIncident.github_issue_number} no GitHub
                  </a>
                ) : (
                  <button disabled={incBusy} onClick={() => syncIncidentGithub(selectedIncident.id)} className="text-xs bg-teal-500 text-slate-950 disabled:opacity-50 font-semibold px-3 py-1.5 rounded-lg">
                    Abrir Issue no GitHub
                  </button>
                )}
                {selectedIncident.status !== "closed" && (
                  <>
                    <input
                      value={fixedVerInput}
                      onChange={(e) => setFixedVerInput(e.target.value)}
                      placeholder="Corrigido na v..."
                      className="text-xs bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 w-32 font-mono"
                    />
                    <button disabled={incBusy} onClick={() => updateIncidentStatusAction(selectedIncident.id, "closed", fixedVerInput)} className="text-xs bg-emerald-950 hover:bg-emerald-900 disabled:opacity-50 text-emerald-200 border border-emerald-800 px-3 py-1.5 rounded-lg">
                      Marcar como Fechado
                    </button>
                  </>
                )}
                {selectedIncident.status !== "ignored" && (
                  <button disabled={incBusy} onClick={() => updateIncidentStatusAction(selectedIncident.id, "ignored")} className="text-xs bg-slate-800 hover:bg-slate-700 disabled:opacity-50 border border-slate-600 px-3 py-1.5 rounded-lg">
                    Ignorar
                  </button>
                )}
                {selectedIncident.status !== "open" && (
                  <button disabled={incBusy} onClick={() => updateIncidentStatusAction(selectedIncident.id, "open")} className="text-xs bg-amber-950 hover:bg-amber-900 disabled:opacity-50 text-amber-200 border border-amber-800 px-3 py-1.5 rounded-lg">
                    Reabrir
                  </button>
                )}
              </div>
            </div>

            <div className="p-5 overflow-y-auto space-y-4">
              <div className="space-y-1">
                <div className="text-xs font-semibold text-slate-300">Mensagem</div>
                <pre className="bg-slate-950 border border-slate-800 rounded-lg p-3 text-xs text-rose-300 overflow-x-auto whitespace-pre-wrap">{selectedIncident.message}</pre>
              </div>

              {(selectedIncident.last_screen || selectedIncident.last_screen_rle) && (
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs font-semibold text-slate-300">Tela 80×25 no Momento do Erro</div>
                    {selectedIncident.last_screen !== "[tela sensivel omitida]" && (
                      <div className="flex items-center gap-2">
                        {selectedIncident.last_screen_rle && (
                          <>
                            {selectedIncident.last_screen && (
                              <div className="inline-flex rounded border border-slate-600 overflow-hidden text-[11px]">
                                <button
                                  type="button"
                                  aria-pressed={screenViewMode === "putty"}
                                  onClick={() => setScreenViewMode("putty")}
                                  className={`px-2 py-0.5 ${screenViewMode === "putty" ? "bg-teal-500 text-slate-950 font-semibold" : "bg-slate-800 text-slate-300 hover:bg-slate-700"}`}
                                >
                                  PuTTY
                                </button>
                                <button
                                  type="button"
                                  aria-pressed={screenViewMode === "text"}
                                  onClick={() => setScreenViewMode("text")}
                                  className={`px-2 py-0.5 ${screenViewMode === "text" ? "bg-teal-500 text-slate-950 font-semibold" : "bg-slate-800 text-slate-300 hover:bg-slate-700"}`}
                                >
                                  Texto
                                </button>
                              </div>
                            )}
                            <a
                              href={`${APP_BASE}/api/admin/incidents/${selectedIncident.id}/screenshot.png?download=1`}
                              download={`incidente_${selectedIncident.id}_putty.png`}
                              className="text-[11px] bg-slate-800 hover:bg-slate-700 border border-slate-600 px-2 py-0.5 rounded text-teal-300"
                            >
                              Baixar PNG
                            </a>
                          </>
                        )}
                        {selectedIncident.last_screen && (
                          <button type="button" onClick={() => copyText(selectedIncident.last_screen, "Tela 80×25")} className="text-[11px] bg-slate-800 hover:bg-slate-700 border border-slate-600 px-2 py-0.5 rounded text-slate-200">
                            Copiar texto
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                  {selectedIncident.last_screen === "[tela sensivel omitida]" ? (
                    <div className="bg-amber-950/40 border border-amber-800 rounded-lg p-3 text-xs text-amber-300">
                      Captura omitida automaticamente por conter tela sensível (senha/certificado/token).
                    </div>
                  ) : screenViewMode === "putty" && selectedIncident.last_screen_rle ? (
                    <PuttyScreen rle={selectedIncident.last_screen_rle} />
                  ) : (
                    <pre className="bg-black border border-slate-700 rounded-lg p-3 text-[11px] leading-[1.15] text-emerald-300 font-mono whitespace-pre overflow-x-auto">{selectedIncident.last_screen}</pre>
                  )}
                </div>
              )}

              {(selectedIncident.last_stack || []).length > 0 && (
                <div className="space-y-1">
                  <div className="flex items-center justify-between">
                    <div className="text-xs font-semibold text-slate-300">Call Stack</div>
                    <button onClick={() => copyText(selectedIncident.last_stack.join("\n"), "Call Stack")} className="text-[11px] text-teal-400 hover:underline">Copiar stack</button>
                  </div>
                  <div className="bg-slate-950 border border-slate-800 rounded-lg p-3 text-xs font-mono overflow-x-auto space-y-0.5">
                    {selectedIncident.last_stack.map((fr, idx) => (
                      <div key={idx} className={idx === 0 ? "text-rose-300 font-semibold" : "text-slate-300"}>
                        #{idx} {fr}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {(selectedIncident.last_breadcrumbs || []).length > 0 && (
                <div className="space-y-1">
                  <div className="text-xs font-semibold text-slate-300">Trilha de Navegação (mais recente primeiro)</div>
                  <ul className="bg-slate-950 border border-slate-800 rounded-lg p-3 text-xs text-slate-300 space-y-1 font-mono max-h-48 overflow-y-auto">
                    {[...selectedIncident.last_breadcrumbs].reverse().map((b, idx) => (
                      <li key={idx} className={typeof b === "object" && b.texto === "[tela sensivel omitida]" ? "text-amber-400" : ""}>
                        {typeof b === "string" ? b : `${b.ts || ""} [${b.tipo || "tela"}] ${b.texto || ""} ${b.origem ? `(${b.origem})` : ""}`}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="space-y-1">
                <div className="text-xs font-semibold text-slate-300">Últimas Ocorrências ({selectedEvents.length})</div>
                <div className="overflow-x-auto bg-slate-950 border border-slate-800 rounded-lg">
                  <table className="w-full text-[11px] text-left">
                    <thead className="uppercase text-slate-500 border-b border-slate-800">
                      <tr>
                        <th className="px-3 py-2">Data</th>
                        <th className="px-3 py-2">Cliente</th>
                        <th className="px-3 py-2">Filial/Usuário</th>
                        <th className="px-3 py-2">Host/Alias</th>
                        <th className="px-3 py-2">Versão</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800">
                      {selectedEvents.map((ev) => (
                        <tr key={ev.id}>
                          <td className="px-3 py-1.5 font-mono text-slate-400">{ev.created_at}</td>
                          <td className="px-3 py-1.5">{ev.razao_social || fmtCnpj(ev.cnpj)}</td>
                          <td className="px-3 py-1.5 font-mono">{ev.filial || "-"} / {ev.usuario || "-"}</td>
                          <td className="px-3 py-1.5 font-mono text-slate-400">{ev.hostname || "-"} / {ev.alias_ativo || "-"}</td>
                          <td className="px-3 py-1.5 font-mono">{ev.melinux_version || "-"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
