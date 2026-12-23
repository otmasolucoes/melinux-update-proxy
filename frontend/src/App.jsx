import React, { useEffect, useRef, useState } from "react";

const APP_BASE = window.location.pathname.replace(/\/index\.html$/, "").replace(/\/+$/, "");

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

  const showToast = (msg) => {
    setToast(msg);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(""), 3500);
  };

  const handleApiError = (err) => {
    if (err && err.status === 401) {
      setAuth({ checked: true, user: null, githubConfigured: false });
      showToast("Sessão expirada. Faça login novamente.");
      return;
    }
    showToast(`Erro: ${err?.message || "falha na requisição"}`);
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
      const [c, l, r] = await Promise.all([
        api("/api/admin/clients"),
        api("/api/admin/logs?limit=100"),
        api(`/api/admin/releases${forceReleases ? "?force=true" : ""}`)
      ]);
      setClients(c.clients || []);
      setLogs(l.logs || []);
      setReleases(r.releases || []);
    } catch (e) {
      handleApiError(e);
    } finally {
      setLoading(false);
    }
  };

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
        {toast && <div className="fixed bottom-4 right-4 bg-teal-500 text-slate-950 font-medium text-sm px-4 py-2 rounded-lg shadow-lg z-50">{toast}</div>}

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
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
            <div className="text-xs text-slate-400">Acessos Recentes</div>
            <div className="text-2xl font-bold text-teal-400 mt-1">{logs.length}</div>
          </div>
        </div>

        <div className="flex flex-wrap gap-2 border-b border-slate-800 pb-3">
          {[
            ["clients", `Clientes (${clients.length})`],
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
    </div>
  );
}
