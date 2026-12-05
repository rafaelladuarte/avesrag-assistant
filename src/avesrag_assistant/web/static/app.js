// Página do beta (plano_assistant4.md §5). JS puro, sem build. Todo texto vindo da API entra
// por textContent, nunca por innerHTML.
(function () {
  "use strict";

  var raiz = document.getElementById("app");
  var CHAVE = "avesrag_sessao";
  var LIMITE = 1000;
  var EXEMPLOS = [
    "Azul brilhante, bico preto, comendo frutas",
    "Marrom, andando no chão, perto de um ninho de barro",
    "Grande e preta, voando em círculos",
  ];
  var estado = {
    visao: null, // a última resposta da API
    tela: "inicio", // inicio | conversa | detalhe
    detalhe: null,
    vindoDe: [], // { species_id, nome } das aves abertas antes, pelo "Pode ser confundido com"
    origem: "candidatas", // de onde veio o detalhe: candidatas | explorar | fila | retrato
    catalogo: null, // as espécies do "Explorar aves", carregadas uma vez
    escopo: null, // { especies, regiao }: quantas aves a busca conhece (P15)
    busca: "",
    familia: null,
    onde: null, // o filtro "Onde" do Explorar: { param: {uf} | {cidade}, lugar, no_escopo, frequencias }
    ondeUI: { cidade: "", opcoes: [], sugestoes: [], aviso: null, ocupado: false },
    ordenar: "nome", // a ordem das aves no Explorar: "nome" ou "vistas" (eBird da região)
    rolarParaLista: false, // no celular, depois de escolher um grupo, a página desce até a lista
    ordem: null, // o filtro da lateral do "Explorar aves": uma ordem ou uma família (nomes populares)
    ordensAbertas: {}, // as ordens com as famílias à vista na lateral
    lateralAberta: false, // no celular, a lateral fica recolhida
    papel: null, // "curadoria" libera a edição da ficha
    editando: false,
    edicao: null, // os campos editáveis da espécie aberta
    campoAberto: null, // o caminho do campo com o editor aberto
    rascunhoValor: null,
    rascunhoMotivo: "",
    avisoCuradoria: null,
    novaFoto: { url: "", autor: "", licenca: "", link: "" },
    rascunho: "",
    // A3.1 (plano_ciclo4.md §3.1): onde e quando a pessoa viu a ave, o mesmo nas duas entradas.
    // { geocodigo, nome, uf, origem, data } depois de confirmado; a coordenada nunca fica aqui
    lugar: null,
    lugarUI: { modo: "inicio", aviso: "", opcoes: [], achado: null, cidade: "" },
    ocupado: false,
    etapa: 0, // etapa do indicador de espera
    erro: null, // { texto, repetir: { texto, id } da mensagem a reenviar, ou null }
    mapa: null, // o desenho das regiões imediatas (A5.4): null | "carregando" | "erro" | objeto
    mapaPronto: null, // { species_id, svg }: o mapa da ficha aberta, montado uma vez
    fotoAtual: 0, // a imagem da galeria da ficha aberta
    chatAberto: false, // o painel do chat da espécie
    focoChat: null, // o id que recebe o foco depois de abrir ou fechar o painel
    chat: null, // A5.7: { species_id, trocas: [{ pergunta, tipo, texto, fontes }], rascunho, ocupado, erro }
    // NA3: a API oferece o "Monte o retrato da ave" (retrato.js); null enquanto não se sabe: a escolha
    // aparece logo e não cai no formulário de texto por uma resposta lenta ou falha (05/12)
    retratoLigado: null,
    acerto: null, // A5.9: { retrato, texto, medida, origem }, do config/api.yaml pela API
    modoTexto: false, // com o retrato ligado, o formulário de texto só aparece em #descrever
  };
  // A5.7: o chat da espécie manda as últimas perguntas da pessoa, nunca as respostas (plano §3.3)
  var HISTORICO_CHAT = 2;
  var LIMITE_RECONHECER = 4; // itens de "Como reconhecer" antes do "Ver mais" (2 linhas no computador)
  var LIMITE_PERGUNTA = 300;
  var PERGUNTAS_PRONTAS = ["O que ela come?", "Como é o ninho?", "Onde ela vive no Brasil?"];
  var timers = [];

  // -- utilidades ---------------------------------------------------------------

  function el(tag, attrs) {
    var no = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) return;
      if (k === "class") no.className = v;
      else if (k === "texto") no.textContent = v;
      else if (k.slice(0, 2) === "on") no.addEventListener(k.slice(2), v);
      else no.setAttribute(k, v === true ? "" : v);
    });
    function juntar(f) {
      if (f === null || f === undefined || f === false) return;
      if (Array.isArray(f)) return f.forEach(juntar);
      no.appendChild(typeof f === "string" ? document.createTextNode(f) : f);
    }
    for (var i = 2; i < arguments.length; i++) juntar(arguments[i]);
    return no;
  }

  // V2 (plano_telas.md §10.2): o nome com a inicial maiúscula, como no template ("Bem-te-vi");
  // a base guarda os nomes como o WikiAves, em minúscula.
  function nomeProprio(n) {
    return n ? n.charAt(0).toUpperCase() + n.slice(1) : n;
  }
  function ajustarVisao(v) {
    if (v && v.lugar && !estado.lugar) {
      estado.lugar = { geocodigo: null, nome: v.lugar.nome, uf: v.lugar.uf, origem: null, data: v.lugar.data };
    }
    if (v) {
      (v.candidatas || []).forEach(function (c) { c.nome = nomeProprio(c.nome); });
      if (v.confirmada) v.confirmada.nome = nomeProprio(v.confirmada.nome);
    }
    return v;
  }
  function ajustarDetalhe(d) {
    d.nome = nomeProprio(d.nome);
    (d.confusoes || []).forEach(function (c) { c.nome = nomeProprio(c.nome); });
    return d;
  }

  function icone(caminhos, tam) {
    var s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("viewBox", "0 0 24 24");
    s.setAttribute("width", tam || 18);
    s.setAttribute("height", tam || 18);
    s.setAttribute("fill", "none");
    s.setAttribute("stroke", "currentColor");
    s.setAttribute("stroke-width", "2");
    s.setAttribute("stroke-linecap", "round");
    s.setAttribute("stroke-linejoin", "round");
    s.setAttribute("aria-hidden", "true");
    caminhos.forEach(function (d) {
      var p = document.createElementNS("http://www.w3.org/2000/svg", "path");
      p.setAttribute("d", d);
      s.appendChild(p);
    });
    return s;
  }
  // -- mapa "Onde ocorre no Brasil" (A5.4, plano_mapa.md §3.2) ------------------
  // O desenho (75 KB) só é baixado quando uma ficha com mapa abre, e o navegador o guarda.

  var SVG = "http://www.w3.org/2000/svg";
  function svgEl(tag, attrs) {
    var no = document.createElementNS(SVG, tag);
    Object.keys(attrs || {}).forEach(function (k) { no.setAttribute(k, attrs[k]); });
    return no;
  }

  function carregarMapa() {
    if (estado.mapa) return;
    estado.mapa = "carregando";
    fetch("/static/mapa_regioes.json")
      .then(function (r) { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then(function (m) { estado.mapa = m; })
      .catch(function () { estado.mapa = "erro"; })
      .then(function () { if (estado.tela === "detalhe") desenhar(); });
  }

  function desenhoDoMapa(d) {
    var o = d.ocorrencia;
    if (estado.mapaPronto && estado.mapaPronto.species_id === d.species_id) return estado.mapaPronto.svg;
    var m = estado.mapa;
    var resumo = "Mapa do Brasil por região, com a frequência da ave nas listas do eBird"
      + (o.mais_frequente.length ? "; mais frequente em " + o.mais_frequente.join(", ") : "") + ".";
    var svg = svgEl("svg", { viewBox: "0 0 " + m.largura + " " + m.altura, role: "img", "aria-label": resumo });
    var defs = svgEl("defs");
    var hachura = svgEl("pattern", { id: "hachura-mapa", width: 8, height: 8, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" });
    hachura.appendChild(svgEl("rect", { width: 8, height: 8, class: "fundo-sem-dados" }));
    hachura.appendChild(svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 8, class: "risco-sem-dados" }));
    defs.appendChild(hachura);
    svg.appendChild(defs);
    var regioes = svgEl("g", { class: "regioes" });
    Object.keys(m.regioes).forEach(function (cod) {
      regioes.appendChild(svgEl("path", { d: m.regioes[cod], class: "faixa-" + (o.regioes[cod] || "sem_dados") }));
    });
    svg.appendChild(regioes);
    svg.appendChild(svgEl("path", { d: m.ufs, class: "divisas" }));
    estado.mapaPronto = { species_id: d.species_id, svg: svg };
    return svg;
  }

  function secaoMapa(d) {
    var o = d.ocorrencia;
    if (!o) return null;
    carregarMapa();
    var desenho = estado.mapa === "erro"
      ? el("p", { class: "restantes", texto: "Não foi possível carregar o mapa." })
      : typeof estado.mapa === "object" && estado.mapa
        ? el("div", { class: "mapa" }, desenhoDoMapa(d))
        : el("div", { class: "mapa mapa-carregando", "aria-busy": "true" }, el("span", { class: "restantes", texto: "Carregando o mapa..." }));
    var legenda = el("ul", { class: "legenda-mapa" }, o.legenda.map(function (f) {
      return el("li", {},
        el("span", { class: "amostra faixa-" + f.chave, "aria-hidden": "true" }),
        el("span", {}, el("b", { texto: f.rotulo }), " " + f.descricao));
    }));
    return el("div", { class: "ocorrencia" },
      el("h2", { texto: "Onde ocorre no Brasil" }),
      desenho,
      o.mais_frequente.length ? el("p", {}, el("b", { texto: "Mais frequente em: " }), o.mais_frequente.join("; ") + ".") : null,
      legenda);
  }

  var SETA = ["M5 12h14", "m13 6 6 6-6 6"];
  var PINO = ["M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z", "M12 12.2a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2z"];
  var VOLTAR = ["M19 12H5", "m11 18-6-6 6-6"];

  function guardar(id) {
    try {
      if (id) sessionStorage.setItem(CHAVE, id);
      else sessionStorage.removeItem(CHAVE);
    } catch (e) {}
  }
  function lembrada() {
    try {
      return sessionStorage.getItem(CHAVE);
    } catch (e) {
      return null;
    }
  }

  function api(metodo, caminho, corpo) {
    var opcoes = { method: metodo, credentials: "same-origin", headers: {} };
    if (corpo !== undefined) {
      opcoes.headers["Content-Type"] = "application/json";
      opcoes.body = JSON.stringify(corpo);
    }
    return fetch(caminho, opcoes).then(function (r) {
      return r.text().then(function (t) {
        var dados = null;
        try {
          dados = t ? JSON.parse(t) : null;
        } catch (e) {}
        if (!r.ok) {
          var erro = new Error((dados && dados.erro) || "Tive um problema agora. Tente de novo em instantes.");
          erro.status = r.status;
          throw erro;
        }
        return dados;
      });
    });
  }

  function limparTimers() {
    timers.forEach(clearTimeout);
    timers = [];
  }

  function aoEsperar() {
    limparTimers();
    estado.etapa = 0;
    timers.push(
      setTimeout(function () {
        estado.etapa = 1;
        desenhar();
      }, 1200)
    );
  }

  // -- ações --------------------------------------------------------------------

  // Um id por mensagem: o "Tentar de novo" repete o mesmo, e a API não processa duas vezes
  // a mensagem que chegou mas demorou (planos/plano_ciclo0.md §3.4).
  function idMensagem() {
    var bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (b) { return ("0" + b.toString(16)).slice(-2); }).join("");
  }

  function enviar(texto, id) {
    texto = (texto || "").trim();
    if (!texto || estado.ocupado) return;
    id = id || idMensagem();
    estado.ocupado = true;
    estado.erro = null;
    estado.tela = "conversa";
    var previa = estado.visao;
    if (previa) {
      previa = JSON.parse(JSON.stringify(previa));
      previa.mensagens.push({ papel: "usuario", texto: texto });
      previa.pergunta = null;
      previa.candidatas = [];
      estado.visao = previa;
    }
    aoEsperar();
    desenhar();
    rolarParaUltimo();
    var passo = estado.visao && estado.visao.id
      ? Promise.resolve(estado.visao.id)
      : api("POST", "/api/sessoes").then(function (v) {
          estado.visao = ajustarVisao(v);
          guardar(v.id);
          return mandarLugar("/api/sessoes/" + encodeURIComponent(v.id)).then(function () { return v.id; });
        });
    passo
      .then(function (sessaoId) {
        return api("POST", "/api/sessoes/" + encodeURIComponent(sessaoId) + "/mensagens", { texto: texto, id: id });
      })
      .then(function (v) {
        estado.visao = ajustarVisao(v);
        estado.rascunho = "";
      })
      .catch(function (e) {
        if (e.status === 404) {
          guardar(null);
          estado.visao = null;
          estado.tela = "inicio";
        }
        estado.erro = { texto: e.message, repetir: e.status === 404 ? null : { texto: texto, id: id } };
        if (estado.visao && estado.visao.mensagens.length && estado.visao.mensagens.slice(-1)[0].papel === "usuario") {
          estado.visao.mensagens.pop(); // a mensagem não chegou: sai da tela, vai para o campo
          estado.rascunho = texto;
        }
      })
      .then(function () {
        estado.ocupado = false;
        limparTimers();
        desenhar();
        var alvo = document.querySelector("[data-foco]");
        if (alvo) alvo.focus({ preventScroll: true });
        rolarParaUltimo();
      });
  }

  // V6 (plano_telas.md §10.2): a cada resposta, e ao voltar da ficha, a tela vai até a pergunta,
  // as candidatas ou o resultado novo, em vez de ficar no topo da conversa.
  function rolarParaUltimo() {
    if (estado.tela !== "conversa") return;
    var alvos = raiz.querySelectorAll(".conversa > .pergunta, .conversa > .candidatas, .conversa > .espera, .conversa > .erro");
    var alvo = alvos[alvos.length - 1];
    if (!alvo || !alvo.scrollIntoView) return;
    var calmo = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    // as candidatas são altas: começam no topo; a pergunta e a espera ficam no meio, com o balão de antes à vista
    var bloco = alvo.classList.contains("candidatas") ? "start" : "center";
    alvo.scrollIntoView({ block: bloco, behavior: calmo ? "auto" : "smooth" });
  }

  function novaConversa() {
    guardar(null);
    limparTimers();
    estado.visao = null;
    estado.detalhe = null;
    estado.tela = "inicio";
    estado.rascunho = "";
    estado.erro = null;
    estado.modoTexto = false;
    if (location.hash) history.replaceState(null, "", location.pathname);
    desenhar();
    window.scrollTo(0, 0);
  }

  function abrirDetalhe(speciesId, origem) {
    estado.origem = origem;
    // a volta da ficha para o Explorar cai no mesmo ponto da lista (05/12)
    estado.rolagemExplorar = origem === "explorar" ? window.scrollY : null;
    if (origem === "explorar") estado.hashExplorar = decodeURIComponent(location.hash.replace(/^#/, "")) || "explorar"; // o filtro, para o "Voltar"
    estado.vindoDe = []; // as aves de onde a pessoa veio pelo "Pode ser confundido com"
    location.hash = "especie/" + encodeURIComponent(speciesId); // o hashchange carrega e desenha
  }

  function carregarDetalhe(speciesId) {
    estado.erro = null;
    api("GET", "/api/especies/" + encodeURIComponent(speciesId))
      .then(function (d) {
        if (!estado.detalhe || estado.detalhe.species_id !== d.species_id) {
          estado.edicao = null; estado.editando = false; estado.campoAberto = null; estado.avisoCuradoria = null; estado.fotoAtual = 0; estado.reconhecerAberto = false;
        }
        var topo = estado.vindoDe[estado.vindoDe.length - 1];
        if (topo && topo.species_id === d.species_id) estado.vindoDe.pop(); // voltou pelo navegador
        estado.detalhe = ajustarDetalhe(d);
        if (!estado.chat || estado.chat.species_id !== d.species_id) {
          estado.chat = { species_id: d.species_id, trocas: [], rascunho: "", ocupado: false, erro: null, rolagem: null };
          estado.chatAberto = false;
        }
        estado.tela = "detalhe";
        if (estado.origem === "fila") carregarTextoWa(d.species_id);
        desenhar();
        window.scrollTo(0, 0);
      })
      .catch(function (e) {
        estado.erro = { texto: e.message, repetir: null };
        estado.tela = estado.origem === "fila" ? "fila" : estado.origem === "retrato" ? "retrato"
          : estado.catalogo || estado.origem === "explorar" ? "explorar" : "inicio";
        desenhar();
      });
  }

  // texto do WikiAves colado à mão na revisão (temporário; só curadoria)
  function carregarTextoWa(speciesId) {
    if (estado.textoWa && estado.textoWa.species_id === speciesId) return;
    estado.textoWa = null;
    api("GET", "/api/curadoria/fila/" + encodeURIComponent(speciesId) + "/texto")
      .then(function (r) { estado.textoWa = r; estado.textoWaRascunho = r.texto; desenhar(); })
      .catch(function () {});
  }

  function salvarTextoWa() {
    var id = estado.detalhe.species_id;
    estado.avisoTextoWa = null;
    api("PUT", "/api/curadoria/fila/" + encodeURIComponent(id) + "/texto", { texto: estado.textoWaRascunho || "" })
      .then(function (r) {
        estado.textoWa = r; estado.textoWaRascunho = r.texto; estado.fila = null;
        estado.avisoTextoWa = { erro: false, texto: r.texto ? "Texto salvo (" + r.texto.length + " caracteres)." : "Texto removido." };
        desenhar();
      })
      .catch(function (e) { estado.avisoTextoWa = { erro: true, texto: e.message }; desenhar(); });
  }

  // tira a espécie da fila de revisão (a revisão dela terminou)
  function concluirRevisao(speciesId, nome, voltar) {
    api("POST", "/api/curadoria/fila/" + encodeURIComponent(speciesId) + "/concluir")
      .then(function () {
        estado.fila = (estado.fila || []).filter(function (e) { return e.species_id !== speciesId; });
        estado.avisoFila = { id: speciesId, nome: nome };
        if (voltar) location.hash = "revisao"; else desenhar();
      })
      .catch(function (e) { estado.erro = { texto: e.message, repetir: null }; desenhar(); });
  }

  function desfazerRevisao() {
    var a = estado.avisoFila;
    if (!a) return;
    api("DELETE", "/api/curadoria/fila/" + encodeURIComponent(a.id) + "/concluir")
      .then(function () { estado.avisoFila = null; estado.fila = null; aplicarHash(); })
      .catch(function (e) { estado.erro = { texto: e.message, repetir: null }; desenhar(); });
  }

  function painelRevisao() {
    if (estado.papel !== "curadoria" || estado.origem !== "fila") return null;
    var d = estado.detalhe;
    return el("section", { class: "curadoria" },
      el("div", { class: "curadoria-topo" },
        el("div", {}, el("b", { texto: "Revisão da ficha" }),
          el("span", { class: "restantes", texto: " Quando terminar de conferir esta ave, marque como revisada: ela sai da fila." })),
        el("button", { class: "botao", type: "button", onclick: function () { concluirRevisao(d.species_id, d.nome, true); } }, "Marcar como revisada")));
  }

  function painelTextoWa() {
    if (estado.papel !== "curadoria" || estado.origem !== "fila" || !estado.textoWa) return null;
    var area = el("textarea", { id: "texto-wa", rows: "12", maxlength: "60000",
      placeholder: "Cole aqui o texto completo da página do WikiAves desta ave (descrição, comportamento e ambiente, voz e hábitos).",
      oninput: function () { estado.textoWaRascunho = area.value; } });
    area.value = estado.textoWaRascunho || "";
    var aviso = estado.avisoTextoWa
      ? el("div", { class: estado.avisoTextoWa.erro ? "erro" : "confirmada", role: estado.avisoTextoWa.erro ? "alert" : "status" }, estado.avisoTextoWa.texto)
      : null;
    return el("section", { class: "curadoria" },
      el("div", { class: "curadoria-topo" },
        el("div", {}, el("b", { texto: "Texto do WikiAves (temporário)" }),
          el("span", { class: "restantes", texto: " Fica guardado só para a extração das três partes; não aparece na ficha nem na conversa." }))),
      aviso, area,
      el("div", { class: "botoes" },
        el("button", { class: "botao botao-pequeno", type: "button", onclick: salvarTextoWa }, "Salvar texto"),
        estado.textoWa.atualizado_em ? el("span", { class: "restantes", texto: "Salvo em " + estado.textoWa.atualizado_em + " por " + estado.textoWa.atualizado_por }) : null));
  }

  function carregarCatalogo() {
    if (estado.catalogo) return Promise.resolve();
    return api("GET", "/api/especies").then(function (itens) {
      itens.forEach(function (e) { e.nome = nomeProprio(e.nome); });
      estado.catalogo = itens;
    });
  }

  function telaDaConversa() {
    return estado.visao && estado.visao.mensagens.length > 1 ? "conversa" : "inicio";
  }

  // A navegação usa o hash (#explorar, #especie/<id>) para o botão voltar do navegador funcionar.
  function aplicarHash() {
    var h = decodeURIComponent(location.hash.replace(/^#/, ""));
    if (h === "revisao") {
      estado.tela = "fila";
      estado.erro = null;
      api("GET", "/api/curadoria/fila")
        .then(function (f) { estado.fila = f; })
        .catch(function (e) { estado.erro = { texto: e.message, repetir: null }; })
        .then(function () { desenhar(); window.scrollTo(0, 0); });
      desenhar();
    } else if (/^explorar(\/|\?|$)/.test(h)) { // #explorar[/ordem[/família]][?uf=..|?cidade=..]
      estado.tela = "explorar";
      estado.erro = null;
      var rolagem = estado.rolagemExplorar || 0; // voltando de uma ficha aberta daqui
      var paraLista = estado.rolarParaLista;
      estado.rolagemExplorar = null; estado.rolarParaLista = false;
      var caminho = h.split("?")[0], param = ondeDaConsulta(h.split("?")[1]);
      Promise.all([carregarCatalogo(), carregarOnde(param)])
        .catch(function (e) { estado.erro = { texto: e.message, repetir: null }; })
        .then(function () {
          filtroDoHash(caminho.split("/").slice(1));
          desenhar();
          var alvo = document.getElementById("explorar-lista");
          if (paraLista && alvo) alvo.scrollIntoView({ block: "start" }); else window.scrollTo(0, rolagem);
        });
      if (estado.catalogo) filtroDoHash(caminho.split("/").slice(1));
      desenhar();
    } else if (h === "descrever") {
      estado.modoTexto = true;
      estado.tela = telaDaConversa();
      estado.erro = null;
      desenhar();
      window.scrollTo(0, 0);
      var campo = document.getElementById("descricao");
      if (campo) campo.focus();
    } else if (h === "retrato") {
      estado.tela = "retrato";
      estado.erro = null;
      desenhar();
      window.scrollTo(0, 0);
    } else if (h.indexOf("especie/") === 0) {
      carregarDetalhe(h.slice(8));
    } else {
      estado.modoTexto = false;
      estado.tela = telaDaConversa();
      estado.erro = null;
      desenhar();
      rolarParaUltimo();
    }
  }

  function votar(voto) {
    api("POST", "/api/sessoes/" + encodeURIComponent(estado.visao.id) + "/voto", { voto: voto })
      .then(function (v) {
        estado.visao = ajustarVisao(v);
        desenhar();
      })
      .catch(function (e) {
        estado.erro = { texto: e.message, repetir: null };
        desenhar();
      });
  }

  // -- peças --------------------------------------------------------------------

  function textoExplorar() {
    return "Explore as " + (estado.escopo ? estado.escopo.especies + " aves" : "aves") + " da base";
  }

  function textoDoEscopo() {
    var e = estado.escopo;
    return (e
      ? "Este teste conhece as " + e.especies + " aves registradas em " + e.regiao + "."
      : "Este teste conhece as aves registradas no Triângulo Mineiro (MG).") +
      " Se você viu a ave em outro lugar, ela pode não estar entre elas.";
  }

  function aviso() {
    return el(
      "div",
      { class: "escopo", role: "note" },
      icone(["M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z", "M12 7.5v3", "M12 13h.01"], 20),
      el("span", { class: "texto-escopo", texto: textoDoEscopo() })
    );
  }

  function blocoErro() {
    if (!estado.erro) return null;
    var e = estado.erro;
    return el(
      "div",
      { class: "erro", role: "alert" },
      el("span", { texto: e.texto }),
      el(
        "div",
        { class: "acoes" },
        e.repetir ? el("button", { class: "botao botao-pequeno", type: "button", onclick: function () { enviar(e.repetir.texto, e.repetir.id); } }, "Tentar de novo") : null,
        el("button", { class: "link-botao", type: "button", onclick: novaConversa }, "Começar de novo")
      )
    );
  }

  function foto(f, texto) {
    var caixa = el("div", { class: "foto" });
    if (f) {
      caixa.appendChild(el("img", { src: f.url, alt: texto || "", loading: "lazy", referrerpolicy: "no-referrer" }));
      caixa.appendChild(
        el("div", { class: "credito" }, el("a", { href: f.link, target: "_blank", rel: "noopener noreferrer" }, f.credito))
      );
    } else {
      caixa.appendChild(el("span", { texto: "Sem foto" }));
    }
    return caixa;
  }

  function espera() {
    var passos = ["Lendo a sua descrição", "Buscando na base de espécies"];
    var linhas = passos.map(function (t, i) {
      var feita = i < estado.etapa;
      var atual = i === estado.etapa;
      return el(
        "div",
        { class: "etapa" + (!feita && !atual ? " pendente" : "") },
        feita ? icone(["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "m8 12 3 3 5-6"], 20) : atual ? el("span", { class: "girar", "aria-hidden": "true" }) : el("span", { class: "vazio", "aria-hidden": "true" }),
        t
      );
    });
    return el("div", { class: "espera", "aria-live": "polite" }, el("span", { class: "titulo", texto: "Procurando a sua ave" }), linhas);
  }

  // -- o lugar (A3.1, plano_ciclo4.md §3.1) -------------------------------------
  // "Usar minha localização" ou a cidade digitada -> o município (POST /api/lugar), que a pessoa
  // confirma com o dia. A posição sai daqui arredondada a 2 casas (~1 km) e o servidor a descarta
  // depois de achar o município. O bloco é o mesmo no texto e no retrato; o estado fica em
  // estado.lugar e estado.lugarUI, e cada desenho do bloco se refaz a partir dele.
  var LUGAR_JANELA = 30; // dias para trás (o limite das observações recentes do eBird)
  var blocosLugar = []; // os nós do bloco na tela, para redesenhar só eles
  var ouvintesLugar = []; // quem manda o lugar à própria sessão quando ele muda (o retrato)

  function lugarLigado() { return !!(estado.escopo && estado.escopo.lugar); }

  function hojeBrasil() {
    // o dia de Brasília, não o do aparelho (en-CA dá AAAA-MM-DD)
    return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Sao_Paulo" }).format(new Date());
  }

  function somarDias(iso, n) {
    var d = new Date(iso + "T12:00:00Z");
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  }

  function textoDoDia(iso) {
    var hoje = hojeBrasil();
    if (iso === hoje) return "hoje";
    if (iso === somarDias(hoje, -1)) return "ontem";
    return "em " + iso.slice(8, 10) + "/" + iso.slice(5, 7);
  }

  function nomeDoLugar(m) { return m.nome + " (" + m.uf + ")"; }

  // o resumo do lugar confirmado, para o cabeçalho da seção do retrato
  function resumoLugar() {
    var l = estado.lugar;
    return l ? nomeDoLugar(l) + ", " + textoDoDia(l.data) : "";
  }

  // manda o lugar confirmado (ou a falta dele) a uma sessão; uma falha não atrapalha a busca
  function mandarLugar(base) {
    var l = estado.lugar;
    if (!lugarLigado()) return Promise.resolve();
    var pedido = l && l.geocodigo
      ? api("POST", base + "/lugar", { geocodigo: l.geocodigo, origem: l.origem, data: l.data })
      : l ? Promise.resolve() : api("DELETE", base + "/lugar");
    return pedido.catch(function () {});
  }

  function mudouLugar() {
    if (estado.visao && estado.visao.id && estado.visao.etapa !== "fim") {
      mandarLugar("/api/sessoes/" + encodeURIComponent(estado.visao.id));
    }
    ouvintesLugar.forEach(function (f) { f(); });
    redesenharLugar();
  }

  function redesenharLugar() {
    // o do retrato fica (a tela dele é o mesmo nó entre as visitas); os outros, só os que estão na tela
    blocosLugar = blocosLugar.filter(function (no) { return no.persistente || document.body.contains(no); });
    blocosLugar.forEach(function (no) { no.replaceChildren.apply(no, conteudoLugar()); });
  }

  function lugarModo(modo, extra) {
    var ui = estado.lugarUI;
    ui.modo = modo;
    ui.aviso = (extra && extra.aviso) || "";
    if (extra && extra.opcoes) ui.opcoes = extra.opcoes;
    if (extra && extra.achado) ui.achado = extra.achado;
    redesenharLugar();
  }

  function respostaLugar(r, origem) {
    if (r.municipio) {
      lugarModo("confirmar", { achado: { geocodigo: r.municipio.geocodigo, nome: r.municipio.nome, uf: r.municipio.uf, origem: origem, data: hojeBrasil() } });
    } else if (r.opcoes) {
      lugarModo("opcoes", { opcoes: r.opcoes });
    } else if (r.fora_do_brasil) {
      lugarModo("inicio", { aviso: "Essa posição fica fora do Brasil. Digite a cidade onde você viu a ave." });
    } else {
      lugarModo("sugestoes", { opcoes: r.sugestoes || [] });
    }
  }

  function usarLocalizacao() {
    if (!navigator.geolocation) {
      lugarModo("inicio", { aviso: "Este navegador não dá a localização. Digite a cidade." });
      return;
    }
    lugarModo("buscando");
    navigator.geolocation.getCurrentPosition(
      function (p) {
        var lat = Math.round(p.coords.latitude * 100) / 100, lon = Math.round(p.coords.longitude * 100) / 100;
        api("POST", "/api/lugar", { lat: lat, lon: lon })
          .then(function (r) { respostaLugar(r, "navegador"); })
          .catch(function (e) { lugarModo("inicio", { aviso: e.message }); });
      },
      function (e) {
        lugarModo("inicio", { aviso: e && e.code === 1
          ? "Sem permissão para a localização. Digite a cidade."
          : "Não consegui pegar a localização. Digite a cidade." });
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 600000 }
    );
  }

  function buscarCidade(cidade) {
    cidade = (cidade || "").trim();
    if (!cidade) return;
    estado.lugarUI.cidade = cidade;
    lugarModo("buscando");
    api("POST", "/api/lugar", { cidade: cidade })
      .then(function (r) { respostaLugar(r, "digitado"); })
      .catch(function (e) { lugarModo("inicio", { aviso: e.message }); });
  }

  function confirmarLugar(achado) {
    estado.lugar = achado;
    estado.lugarUI = { modo: "inicio", aviso: "", opcoes: [], achado: null, cidade: "" };
    mudouLugar();
  }

  function campoCidade() {
    var entrada = el("input", { type: "text", maxlength: "80", class: "lugar-cidade", "aria-label": "Cidade onde você viu a ave",
      placeholder: "ou digite a cidade",
      onkeydown: function (ev) { if (ev.key === "Enter") { ev.preventDefault(); buscarCidade(entrada.value); } },
      oninput: function () { estado.lugarUI.cidade = entrada.value; } });
    entrada.value = estado.lugarUI.cidade;
    return el("div", { class: "lugar-linha" }, entrada,
      el("button", { type: "button", class: "botao-contorno botao-compacto", onclick: function () { buscarCidade(entrada.value); } }, "Buscar"));
  }

  // replaceChildren põe "null" como texto: os nós vazios saem antes
  function conteudoLugar() {
    return montarLugar().filter(function (n) { return n; });
  }

  function montarLugar() {
    if (!lugarLigado()) return [];
    var ui = estado.lugarUI, l = estado.lugar;
    var titulo = el("span", { class: "lugar-titulo" }, icone(PINO, 18), "Onde você viu? (opcional)");
    var aviso = ui.aviso ? el("p", { class: "lugar-aviso", role: "status", texto: ui.aviso }) : null;
    var nota = el("p", { class: "lugar-nota", texto: "Por enquanto o lugar ainda não muda as candidatas. Guardamos só a cidade e o dia, nunca a sua posição exata." });
    if (l) {
      return [titulo, el("div", { class: "lugar-confirmado" },
        el("span", { class: "lugar-escolhido" }, el("b", { texto: nomeDoLugar(l) }), ", " + textoDoDia(l.data)),
        el("button", { type: "button", class: "link-botao", onclick: function () { estado.lugar = null; mudouLugar(); } }, "Tirar"),
        el("button", { type: "button", class: "link-botao", onclick: function () { estado.lugar = null; estado.lugarUI.modo = "inicio"; mudouLugar(); } }, "Trocar"))];
    }
    if (ui.modo === "buscando") {
      return [titulo, el("p", { class: "lugar-nota", role: "status" }, el("span", { class: "girar", "aria-hidden": "true" }), " Procurando…")];
    }
    if (ui.modo === "confirmar" || ui.modo === "outro_dia") {
      var a = ui.achado;
      var pergunta = el("p", { class: "lugar-pergunta" }, "Você viu a ave perto de ", el("b", { texto: nomeDoLugar(a) }), ", ", el("b", { texto: textoDoDia(a.data) }), "?");
      if (ui.modo === "outro_dia") {
        var hoje = hojeBrasil();
        var dia = el("input", { type: "date", class: "lugar-dia", "aria-label": "Dia em que viu a ave", min: somarDias(hoje, -LUGAR_JANELA), max: hoje });
        dia.value = a.data;
        return [titulo, pergunta, el("div", { class: "lugar-linha" }, dia,
          el("button", { type: "button", class: "botao botao-compacto", onclick: function () {
            if (dia.value && dia.value >= dia.min && dia.value <= dia.max) { a.data = dia.value; lugarModo("confirmar"); }
          } }, "Usar este dia"),
          el("button", { type: "button", class: "link-botao", onclick: function () { lugarModo("confirmar"); } }, "Voltar")),
          el("p", { class: "lugar-nota", texto: "Até " + LUGAR_JANELA + " dias atrás." })];
      }
      return [titulo, pergunta, el("div", { class: "lugar-linha" },
        el("button", { type: "button", class: "botao botao-compacto", onclick: function () { confirmarLugar(a); } }, "Sim"),
        el("button", { type: "button", class: "botao-contorno botao-compacto", onclick: function () { lugarModo("inicio"); } }, "Outra cidade"),
        el("button", { type: "button", class: "botao-contorno botao-compacto", onclick: function () { lugarModo("outro_dia"); } }, "Outro dia"))];
    }
    if (ui.modo === "opcoes" || ui.modo === "sugestoes") {
      var escolher = function (m) {
        return el("button", { type: "button", class: "chip", onclick: function () {
          lugarModo("confirmar", { achado: { geocodigo: m.geocodigo, nome: m.nome, uf: m.uf, origem: "digitado", data: hojeBrasil() } });
        } }, nomeDoLugar(m));
      };
      var cab = ui.modo === "opcoes" ? "Há mais de uma cidade com esse nome. Qual delas?"
        : ui.opcoes.length ? "Não achei essa cidade. Você quis dizer:" : "Não achei essa cidade. Confira o nome.";
      return [titulo, el("p", { class: "lugar-pergunta", texto: cab }),
        ui.opcoes.length ? el("div", { class: "lugar-opcoes" }, ui.opcoes.map(escolher)) : null, campoCidade()];
    }
    return [titulo, aviso,
      el("div", { class: "lugar-linha" },
        el("button", { type: "button", class: "botao-contorno botao-compacto", onclick: usarLocalizacao }, icone(PINO, 18), "Usar minha localização")),
      campoCidade(), nota];
  }

  function blocoLugar(persistente) {
    var no = el("div", { class: "lugar", role: "group", "aria-label": "Onde você viu a ave" });
    no.persistente = persistente === true;
    no.replaceChildren.apply(no, conteudoLugar());
    blocosLugar.push(no);
    return no;
  }

  // -- telas --------------------------------------------------------------------

  // NA3: com o retrato ligado, o início é só a escolha entre as duas entradas; cada uma abre a
  // própria tela (#retrato ou #descrever), e o voltar do navegador traz a escolha de novo.
  // A5.9: cada cartão tem uma animação curta do que a entrada faz e a taxa de acerto dela; os
  // números vêm do config/api.yaml (`acerto_entradas`), nunca deste arquivo.

  // a descrição é digitada, o AvesRAG pergunta o que faltou e a pessoa responde
  function animTexto() {
    return el("span", { class: "anim anim-texto", "aria-hidden": "true" },
      el("span", { class: "caixa" },
        el("span", { class: "digitado" }, el("span", { texto: "barriga amarela, faixa branca na cabeça" }))),
      el("span", { class: "balao pergunta", texto: "Ela tinha topete?" }),
      el("span", { class: "balao resposta", texto: "Não reparei" }),
      // o fim da história (05/12): as candidatas chegam, e o quadro não fica com um vazio embaixo
      el("span", { class: "cands-texto" }, [1, 2, 3].map(function (i) {
        return el("span", { class: "cand-t t" + i }, el("span", { class: "cand-foto" }), el("span", { class: "cand-linha" }));
      })));
  }

  // o desenho da tela do retrato pintado parte por parte (cabeça, peito, asas, cauda), um toque de
  // cada vez, e as candidatas aparecendo; os quadros vêm de scripts/gerar_animacao_retrato.py
  function animRetrato() {
    var quadros = [0, 1, 2, 3, 4].map(function (i) {
      return el("img", { class: "q q" + i, src: "/static/animacao/retrato_" + i + ".webp", alt: "", width: "336", height: "292", decoding: "async" });
    });
    var cand = function (i) {
      return el("span", { class: "cand c" + i }, el("span", { class: "cand-foto" }), el("span", { class: "cand-linhas" }, el("span"), el("span")));
    };
    return el("span", { class: "anim anim-retrato", "aria-hidden": "true" },
      el("span", { class: "quadro" }, quadros, el("span", { class: "toque" })),
      el("span", { class: "cands" }, cand(1), cand(2), cand(3)));
  }

  function blocoAcerto(valor, emDesenvolvimento) {
    if (typeof valor !== "number") return null;
    return el("span", { class: "acerto" + (emDesenvolvimento ? " acerto-menor" : "") },
      el("span", { class: "acerto-linha" },
        el("span", { class: "acerto-num", texto: valor + "%" }),
        el("span", { class: "acerto-rot", texto: "de acerto" })),
      el("span", { class: "acerto-barra", "aria-hidden": "true" },
        el("span", { style: "width:" + valor + "%" })));
  }

  function telaEscolha() {
    var a = estado.acerto;
    var entrada = function (o) {
      return el("a", { class: "entrada" + (o.principal ? " entrada-destaque" : ""), href: o.href, id: o.id },
        o.anim,
        el("span", { class: "titulo-entrada" }, o.titulo, icone(SETA, 22)),
        o.selo ? el("span", { class: "selo-dev", texto: o.selo }) : null,
        el("span", { class: "texto-entrada", texto: o.texto }),
        el("span", { class: "rodape-entrada" },
          blocoAcerto(a && a[o.chave], !o.principal),
          o.nota ? el("span", { class: "nota-acerto", texto: o.nota }) : null));
    };
    return el(
      "div", {},
      blocoErro(),
      el("div", { class: "escolha" },
        // o escopo entra no subtítulo (05/12): o aviso azul em cima competia com o título
        el("div", {}, el("h1", { texto: "Que ave você viu?" }),
          el("p", { class: "sub", texto: "Escolha como contar o que você viu. Não precisa de foto nem de gravação." }),
          el("p", { class: "sub sub-escopo" }, icone(["M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z", "M12 7.5v3", "M12 13h.01"], 18),
            el("span", { class: "texto-escopo", texto: textoDoEscopo() }))),
        el("div", { class: "entradas" },
          entrada({
            href: "#retrato", id: "entrar-retrato", chave: "retrato", principal: true, anim: animRetrato(),
            titulo: "Montar o retrato da ave", selo: "Em desenvolvimento",
            texto: "Toque nas cores e nas formas que você lembra. As candidatas aparecem enquanto você monta.",
            nota: a ? "O jeito que mais acerta hoje: as cores de cada parte dizem mais que as palavras." : null,
          }),
          entrada({
            href: "#descrever", id: "entrar-texto", chave: "texto", anim: animTexto(),
            titulo: "Prefiro descrever em texto", selo: "Em desenvolvimento",
            texto: "Escreva com suas palavras. Se faltar algo, o AvesRAG faz até 3 perguntas.",
            nota: a ? "Acerta menos que o retrato: ainda estamos ensinando o AvesRAG a entender descrições livres." : null,
          })),
        // quem já sabe o nome vai direto às fichas (05/12)
        el("p", { class: "ir-explorar" }, "Já sabe qual é? ",
          el("a", { href: "#explorar", class: "link-explorar" }, textoExplorar()),
          " e veja a ficha, as fotos e onde cada uma aparece."),
        a ? el("p", { class: "fonte-acerto", texto: "Taxa de acerto: " + a.medida + ", em " + a.origem + "." }) : null));
  }

  function telaInicio() {
    if (estado.retratoLigado !== false && !estado.modoTexto) return telaEscolha();
    var area = el("textarea", {
      id: "descricao", rows: "4", maxlength: String(LIMITE), "data-foco": "1",
      placeholder: "Pequena, barriga amarela, uma faixa branca na cabeça. Estava num fio gritando alto.",
      oninput: function () { estado.rascunho = area.value; contagem.textContent = area.value.length + " / " + LIMITE; },
    });
    area.value = estado.rascunho;
    var contagem = el("div", { class: "contador", texto: area.value.length + " / " + LIMITE });
    var botao = el("button", { class: "botao", type: "submit", disabled: estado.ocupado }, "Identificar ave", icone(SETA, 20));
    var form = el(
      "form",
      {
        class: "campos",
        onsubmit: function (ev) {
          ev.preventDefault();
          var texto = area.value.trim();
          if (!texto) { area.focus(); return; }
          enviar(texto);
        },
      },
      el(
        "div", { class: "campo" },
        el("label", { for: "descricao" }, "Descrição da ave"), area, contagem,
        el(
          "div", { class: "exemplos" },
          el("span", { texto: "Sem ideia de como começar? Use um exemplo:" }),
          EXEMPLOS.map(function (t) {
            return el("button", { class: "chip", type: "button", onclick: function () { area.value = t; estado.rascunho = t; contagem.textContent = t.length + " / " + LIMITE; area.focus(); } }, t);
          })
        )
      ),
      blocoLugar(),
      el("div", { class: "acoes" }, botao, el("span", { class: "nota", texto: "Quanto mais detalhes, melhor: cores, tamanho, bico e o que a ave fazia." }))
    );
    var como = el(
      "aside", { class: "como" },
      el("div", { class: "ilustracao", "aria-hidden": "true" },
        icone(["M3 17c3-1 5-3 6-6 1-3 3-5 7-5h5l-3 3c0 5-4 10-10 10H3z", "M9 11l-5 6"], 96)),
      el("div", {},
        el("h2", { texto: "Como funciona" }),
        el("ol", {},
          el("li", {}, el("b", { texto: "1" }), "Você descreve o que viu, do seu jeito."),
          el("li", {}, el("b", { texto: "2" }), "Se faltar algo, o AvesRAG faz até 3 perguntas."),
          el("li", {}, el("b", { texto: "3" }), "Você recebe até 5 candidatas e confirma qual é.")
        )
      )
    );
    return el(
      "div", {},
      aviso(), blocoErro(),
      el("div", { class: "inicio" },
        el("div", { class: "inicio-form" },
          el("div", {}, el("h1", { texto: "Que ave você viu?" }),
            el("p", { class: "sub", texto: "Descreva com suas palavras: cores, tamanho, o que ela fazia e onde estava. Não precisa de foto nem de gravação." }),
            estado.retratoLigado
              ? el("p", { class: "trocar-entrada" }, "Lembra mais das cores do que das palavras? ",
                  el("a", { href: "#retrato" }, "Monte o retrato da ave"), ".")
              : null),
          form),
        como)
    );
  }

  function cartaoPrincipal(c) {
    return el(
      "article", { class: "principal" },
      (function () { var f = foto(c.foto, c.nome); f.classList.add("grande"); f.appendChild(el("span", { class: "posicao", texto: "1ª candidata" })); return f; })(),
      el("div", { class: "corpo" },
        el("div", { class: "nome" }, el("h2", { texto: c.nome }), el("span", { class: "cient", texto: c.nome_cientifico })),
        el("div", { class: "dois" },
          el("div", { class: "combina" }, el("b", { texto: "Por que combina" }), el("span", { texto: c.combina.length ? "Bate com o que você contou: " + c.combina.join(", ") + "." : "Sem atributos para comparar ainda." })),
          el("div", { class: "nao" }, el("b", { texto: "Atenção" }), el("span", { texto: c.nao_combina.length ? "Não bate com: " + c.nao_combina.join(", ") + "." : "Nada do que você contou contradiz a ficha." }))
        ),
        el("div", { class: "botoes" },
          el("button", { class: "botao botao-pequeno", type: "button", onclick: function () { enviar(String(c.numero)); } }, "É essa"),
          el("button", { class: "botao-contorno", type: "button", onclick: function () { abrirDetalhe(c.species_id, "candidatas"); } }, "Ver detalhes")))
    );
  }

  function cartaoOutra(c) {
    var f = foto(c.foto, c.nome);
    return el(
      "article", { class: "outra" }, f,
      el("div", { class: "corpo" },
        el("div", { class: "nome" }, el("span", { class: "pos", texto: c.numero + "ª candidata" }), el("h2", { texto: c.nome }), el("span", { class: "cient", texto: c.nome_cientifico })),
        el("p", { class: "restantes", texto: c.combina.length ? "Combina: " + c.combina.join(", ") + "." : "" }),
        el("div", { class: "botoes" },
          el("button", { class: "botao botao-pequeno", type: "button", onclick: function () { enviar(String(c.numero)); } }, "É essa"),
          el("button", { class: "botao-contorno", type: "button", onclick: function () { abrirDetalhe(c.species_id, "candidatas"); } }, "Ver detalhes")))
    );
  }

  function campoMensagem(placeholder) {
    var v = estado.visao;
    var sem = v && v.mensagens_restantes <= 0;
    var entrada = el("input", {
      id: "msg", type: "text", maxlength: String(LIMITE), autocomplete: "off", "data-foco": "1",
      placeholder: placeholder, disabled: estado.ocupado || sem,
    });
    entrada.value = estado.rascunho;
    entrada.addEventListener("input", function () { estado.rascunho = entrada.value; });
    return el(
      "form",
      { class: "enviar", onsubmit: function (ev) { ev.preventDefault(); enviar(entrada.value); } },
      el("div", { class: "campo" }, el("label", { for: "msg", class: "so-leitor", texto: "Sua resposta" }), entrada),
      el("button", { type: "submit", "aria-label": "Enviar", disabled: estado.ocupado || sem }, icone(SETA, 20))
    );
  }

  function telaConversa() {
    var v = estado.visao;
    var partes = [aviso()];
    var topo = el("div", { class: "faixa" },
      el("span", { texto: estado.escopo ? estado.escopo.regiao : "Triângulo Mineiro (MG)" }),
      el("button", { class: "link-botao", type: "button", onclick: novaConversa }, "Identificar outra ave"));
    partes.push(topo);
    var corpo = el("div", { class: "conversa" });
    (v ? v.mensagens : []).forEach(function (m, i) {
      if (i === 0 && m.papel === "assistente") return; // a saudação não precisa na tela
      // o texto que lista as candidatas repete os cartões
      var ultima = i === v.mensagens.length - 1 && m.papel === "assistente";
      if (v.etapa === "confirmacao" && ultima) return;
      // a pergunta aparece no cartão logo abaixo
      if (v.pergunta && ultima && !estado.ocupado) return;
      var texto = m.papel === "usuario" && /^[1-9]$/.test(m.texto.trim()) ? "É a " + m.texto.trim() + "ª candidata" : m.texto;
      corpo.appendChild(el("div", { class: "balao " + m.papel, texto: texto }));
    });
    if (estado.ocupado) corpo.appendChild(espera());
    var erro = blocoErro();
    if (erro) corpo.appendChild(erro);

    if (!estado.ocupado && v) {
      if (v.etapa === "coleta" && v.pergunta) {
        var p = v.pergunta;
        var pontos = el("div", { class: "pontos", "aria-hidden": "true" });
        for (var i = 1; i <= p.de; i++) pontos.appendChild(el("i", { class: i <= p.numero ? "on" : "" }));
        corpo.appendChild(
          el("div", { class: "pergunta" },
            el("div", { class: "passo" }, el("span", { texto: "Pergunta " + p.numero + " de " + p.de + ", no máximo" }), pontos),
            el("p", { class: "texto", texto: p.texto }),
            el("div", { class: "opcoes" }, p.opcoes.map(function (o) {
              return el("button", { class: o === "Não reparei" ? "opcao neutra" : "opcao", type: "button", onclick: function () { enviar(o); } }, o);
            })))
        );
        corpo.appendChild(campoMensagem("Ou responda com suas palavras"));
      } else if (v.etapa === "confirmacao") {
        var lista = el("div", { class: "candidatas" },
          el("p", { class: "intro", texto: (v.candidatas.length === 1 ? "Encontrei 1 ave que combina" : "Encontrei " + v.candidatas.length + " aves que combinam") + " com a sua descrição. Toque em “É essa” na que você viu." }),
          v.candidatas.length ? cartaoPrincipal(v.candidatas[0]) : null,
          v.candidatas.length > 1 ? el("div", { class: "outras" }, v.candidatas.slice(1).map(cartaoOutra)) : null,
          el("div", { class: "nenhuma" },
            el("span", { texto: "Não é nenhuma delas? Conte mais um detalhe e a busca é refeita." }),
            el("button", { class: "botao-contorno", type: "button", onclick: function () { enviar("não"); } }, "Não é nenhuma")));
        corpo.appendChild(lista);
      } else if (v.etapa === "fim") {
        corpo.appendChild(fim(v));
      } else {
        corpo.appendChild(campoMensagem("Escreva aqui"));
      }
      if (v.etapa !== "fim" && v.mensagens_restantes <= 5) {
        corpo.appendChild(el("p", { class: "restantes", texto: v.mensagens_restantes > 0 ? "Restam " + v.mensagens_restantes + " mensagens nesta conversa." : "Esta conversa chegou ao limite de mensagens." }));
      }
    }
    partes.push(corpo);
    return el("div", {}, partes);
  }

  function fim(v) {
    if (v.confirmada) {
      return el("div", { class: "pergunta" },
        el("div", { class: "confirmada" }, icone(["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "m8 12 3 3 5-6"], 22),
          el("span", { texto: "Identificação confirmada: " + v.confirmada.nome + " (" + v.confirmada.nome_cientifico + ")." })),
        el("div", { class: "botoes" },
          el("button", { class: "botao botao-pequeno", type: "button", onclick: function () { abrirDetalhe(v.confirmada.species_id, "candidatas"); } }, "Ver a ficha da espécie"),
          el("button", { class: "botao-contorno", type: "button", onclick: novaConversa }, "Identificar outra ave")),
        feedback(v));
    }
    return el("div", { class: "pergunta" },
      el("p", { class: "texto", texto: "Não consegui identificar a ave desta vez." }),
      el("div", { class: "botoes" }, el("button", { class: "botao botao-pequeno", type: "button", onclick: novaConversa }, "Identificar outra ave")));
  }

  function feedback(v) {
    if (v.voto) {
      return el("div", { class: "feedback" }, el("span", { texto: v.voto === "ajudou" ? "Obrigado. Sua resposta entra na avaliação do AvesRAG." : "Obrigado. Vamos usar isso para melhorar a busca." }));
    }
    return el("div", { class: "feedback" },
      el("span", { texto: "A identificação ajudou? Sua resposta melhora a base." }),
      el("div", { class: "botoes" },
        el("button", { class: "botao-contorno", type: "button", onclick: function () { votar("ajudou"); } }, "Ajudou"),
        el("button", { class: "botao-contorno", type: "button", onclick: function () { votar("nao_ajudou"); } }, "Não ajudou")));
  }


  // -- curadoria da ficha (só convite de curadoria) --------------------------------

  function textoDoValor(c) {
    var v = c.valor;
    if (v === null || v === undefined || (Array.isArray(v) && !v.length)) return "sem valor";
    if (c.tipo === "fotos") return v.length + (v.length === 1 ? " foto" : " fotos") + "; principal: " + v[0].credito;
    if (c.tipo === "bico") return ["comprimento", "espessura"].filter(function (d) { return v[d]; }).map(function (d) { return d + ": " + rotulo(c, d, v[d]); }).join("; ");
    if (c.tipo === "pares") return v.map(function (p) { return rotulo(c, "partes", p.parte) + ": " + rotulo(c, "cores", p.cor); }).join("; ");
    if (Array.isArray(v)) return v.map(function (x) { return rotulo(c, null, x); }).join(", ");
    return c.tipo === "numero" ? String(v).replace(".", ",") : String(v);
  }

  function rotulo(c, grupo, valor) {
    var opcoes = grupo ? (c.opcoes || {})[grupo] : c.opcoes;
    var achada = (opcoes || []).find(function (o) { return o.valor === valor; });
    return achada ? achada.rotulo : valor;
  }

  function carregarEdicao() {
    api("GET", "/api/especies/" + encodeURIComponent(estado.detalhe.species_id) + "/edicao")
      .then(function (e) { estado.edicao = e; desenhar(); })
      .catch(function (e) { estado.avisoCuradoria = { erro: true, texto: e.message }; desenhar(); });
  }

  function abrirCampo(c) {
    estado.campoAberto = c.caminho;
    estado.rascunhoMotivo = "";
    estado.avisoCuradoria = null;
    estado.rascunhoValor = c.valor === null || c.valor === undefined ? (c.tipo === "lista" || c.tipo === "pares" ? [] : c.tipo === "bico" ? {} : "") : JSON.parse(JSON.stringify(c.valor));
    if (c.tipo === "texto_longo" && !c.valor && c.sugestao) estado.rascunhoValor = c.sugestao; // parte do texto gerado
    estado.novaFoto = { url: "", autor: "", licenca: "", link: "" };
    desenhar();
  }

  function depoisDeSalvar(edicao, texto) {
    estado.edicao = edicao;
    estado.campoAberto = null;
    estado.avisoCuradoria = { erro: false, texto: texto };
    return api("GET", "/api/especies/" + encodeURIComponent(edicao.species_id)).then(function (d) {
      estado.detalhe = ajustarDetalhe(d); // a ficha pública já mostra o valor novo
    });
  }

  function salvarCampo(c, remover) {
    var valor = remover ? null : estado.rascunhoValor;
    if (c.tipo === "numero" && !remover) valor = valor === "" ? null : Number(valor);
    if (c.tipo === "bico" && !remover) {
      // Só o que mudou: o que ficou como estava segue vindo da medida (ou da correção anterior).
      var atual = c.valor || {};
      valor = {};
      ["comprimento", "espessura"].forEach(function (d) {
        if (estado.rascunhoValor[d] && estado.rascunhoValor[d] !== atual[d]) valor[d] = estado.rascunhoValor[d];
      });
      if (!Object.keys(valor).length) {
        estado.avisoCuradoria = { erro: true, texto: "Mude o comprimento ou a espessura do bico antes de salvar." };
        desenhar();
        return;
      }
    }
    if (c.tipo === "fotos") {
      valor = estado.rascunhoValor.map(function (f) {
        return f.novo ? { url: f.novo.url, autor: f.novo.autor, licenca: f.novo.licenca, link: f.novo.link } : { link: f.link };
      });
    }
    estado.avisoCuradoria = null;
    api("PUT", "/api/especies/" + encodeURIComponent(estado.edicao.species_id) + "/campos/" + encodeURIComponent(c.caminho),
        { valor: valor, motivo: estado.rascunhoMotivo || null })
      .then(function (e) { return depoisDeSalvar(e, c.rotulo + ": salvo na ficha e na busca."); })
      .catch(function (e) { estado.avisoCuradoria = { erro: true, texto: e.message }; })
      .then(desenhar);
  }

  function voltarAoAutomatico(c) {
    api("DELETE", "/api/especies/" + encodeURIComponent(estado.edicao.species_id) + "/campos/" + encodeURIComponent(c.caminho))
      .then(function (e) { return depoisDeSalvar(e, c.rotulo + ": voltou ao valor das fontes."); })
      .catch(function (e) { estado.avisoCuradoria = { erro: true, texto: e.message }; })
      .then(desenhar);
  }


  function editorDeFotos(c) {
    var lista = estado.rascunhoValor;
    var usadas = {};
    lista.forEach(function (f) { usadas[f.link] = true; });
    var mover = function (i, para) {
      var item = lista.splice(i, 1)[0];
      lista.splice(para, 0, item);
      desenhar();
    };
    var miniatura = function (url) {
      return el("span", { class: "mini-foto" }, el("img", { src: url, alt: "", loading: "lazy", referrerpolicy: "no-referrer" }));
    };
    var selecionadas = el("ol", { class: "fotos-escolhidas" }, lista.map(function (f, i) {
      return el("li", {},
        miniatura(f.url),
        el("span", { class: "legenda-foto" }, i === 0 ? el("b", { texto: "Principal · " }) : null, f.credito),
        el("span", { class: "acoes-foto" },
          i > 0 ? el("button", { class: "link-botao", type: "button", onclick: function () { mover(i, 0); } }, "Tornar principal") : null,
          i > 0 ? el("button", { class: "link-botao", type: "button", onclick: function () { mover(i, i - 1); } }, "Subir") : null,
          i < lista.length - 1 ? el("button", { class: "link-botao", type: "button", onclick: function () { mover(i, i + 1); } }, "Descer") : null,
          lista.length > 1 ? el("button", { class: "link-botao", type: "button", onclick: function () { lista.splice(i, 1); desenhar(); } }, "Remover") : null));
    }));
    var livres = c.opcoes.candidatas.filter(function (o) { return !usadas[o.link]; });
    var disponiveis = el("div", { class: "fotos-disponiveis" }, livres.map(function (o) {
      return el("div", { class: "foto-disponivel" },
        miniatura(o.url),
        el("span", { class: "legenda-foto", texto: o.origem + " · " + o.credito }),
        el("button", { class: "botao-contorno botao-mini", type: "button", disabled: lista.length >= 6,
          onclick: function () { lista.push({ link: o.link, url: o.url, credito: o.credito }); desenhar(); } }, "Adicionar"));
    }));
    var n = estado.novaFoto;
    var campo = function (id, rotuloTexto, chave, tipo) {
      var i = el("input", { id: id, type: tipo || "text", maxlength: "300", oninput: function () { n[chave] = i.value; } });
      i.value = n[chave];
      return el("div", { class: "campo" }, el("label", { for: id, texto: rotuloTexto }), i);
    };
    var lic = el("select", { id: "nova-licenca", onchange: function () { n.licenca = lic.value; } },
      el("option", { value: "" }, "Escolha..."), c.opcoes.licencas.map(function (l) { return el("option", { value: l }, l); }));
    lic.value = n.licenca;
    var porEndereco = el("div", { class: "foto-nova" },
      el("b", { texto: "Adicionar uma foto por endereço" }),
      el("p", { class: "restantes", texto: "Só fotos com licença aberta. O autor e a licença aparecem junto da foto na ficha." }),
      campo("nova-url", "Endereço da imagem (https)", "url", "url"),
      campo("nova-autor", "Autor", "autor"),
      el("div", { class: "campo" }, el("label", { for: "nova-licenca", texto: "Licença" }), lic),
      campo("nova-link", "Página de origem da foto (https)", "link", "url"),
      el("button", { class: "botao-contorno", type: "button", disabled: lista.length >= 6, onclick: function () {
        if (!n.url || !n.autor.trim() || !n.licenca || !n.link) { estado.avisoCuradoria = { erro: true, texto: "Preencha o endereço, o autor, a licença e a página de origem." }; desenhar(); return; }
        lista.push({ link: n.link, url: n.url, credito: "Foto: " + n.autor.trim() + " · " + n.licenca, novo: { url: n.url, autor: n.autor, licenca: n.licenca, link: n.link } });
        estado.novaFoto = { url: "", autor: "", licenca: "", link: "" };
        estado.avisoCuradoria = null;
        desenhar();
      } }, "Adicionar à lista"));
    return el("div", { class: "editor-fotos" },
      el("b", { texto: "Fotos da ficha (a primeira é a principal; no máximo 6)" }), selecionadas,
      livres.length ? el("b", { texto: "Disponíveis nas fontes" }) : null, disponiveis, porEndereco);
  }

  function editorDoCampo(c) {
    var corpo;
    if (c.tipo === "lista") {
      corpo = el("div", { class: "chips", role: "group", "aria-label": c.rotulo },
        c.opcoes.map(function (o) {
          var marcado = estado.rascunhoValor.indexOf(o.valor) !== -1;
          return el("button", { class: "chip-filtro", type: "button", "aria-pressed": marcado ? "true" : "false",
            onclick: function () {
              var i = estado.rascunhoValor.indexOf(o.valor);
              if (i === -1) estado.rascunhoValor.push(o.valor); else estado.rascunhoValor.splice(i, 1);
              desenhar();
            } }, o.rotulo);
        }));
    } else if (c.tipo === "escolha") {
      var sel = el("select", { id: "edit-valor", "data-foco": "1", onchange: function () { estado.rascunhoValor = sel.value; } },
        el("option", { value: "" }, "Escolha..."), c.opcoes.map(function (o) { return el("option", { value: o.valor }, o.rotulo); }));
      sel.value = estado.rascunhoValor || "";
      corpo = el("div", { class: "campo" }, el("label", { for: "edit-valor" }, c.rotulo), sel);
    } else if (c.tipo === "fotos") {
      corpo = editorDeFotos(c);
    } else if (c.tipo === "bico") {
      corpo = el("div", { class: "pares" }, ["comprimento", "espessura"].map(function (dim) {
        var id = "edit-bico-" + dim;
        var s = el("select", { id: id, onchange: function () {
          if (s.value) estado.rascunhoValor[dim] = s.value; else delete estado.rascunhoValor[dim];
        } }, el("option", { value: "" }, "sem alteração"), c.opcoes[dim].map(function (o) { return el("option", { value: o.valor }, o.rotulo); }));
        s.value = estado.rascunhoValor[dim] || "";
        return el("div", { class: "campo" }, el("label", { for: id }, dim === "comprimento" ? "Comprimento do bico" : "Espessura do bico"), s);
      }));
    } else if (c.tipo === "pares") {
      var atuais = {};
      estado.rascunhoValor.forEach(function (p) { atuais[p.parte] = p.cor; });
      corpo = el("div", { class: "pares" }, c.opcoes.partes.map(function (parte) {
        var id = "edit-par-" + parte.valor;
        var s = el("select", { id: id, onchange: function () {
          estado.rascunhoValor = estado.rascunhoValor.filter(function (p) { return p.parte !== parte.valor; });
          if (s.value) estado.rascunhoValor.push({ parte: parte.valor, cor: s.value });
        } }, el("option", { value: "" }, "sem informação"), c.opcoes.cores.map(function (o) { return el("option", { value: o.valor }, o.rotulo); }));
        s.value = atuais[parte.valor] || "";
        return el("div", { class: "campo" }, el("label", { for: id }, parte.rotulo), s);
      }));
    } else if (c.tipo === "numero") {
      var n = el("input", { id: "edit-valor", type: "number", step: "0.1", min: "0.1", "data-foco": "1", oninput: function () { estado.rascunhoValor = n.value; } });
      n.value = estado.rascunhoValor;
      corpo = el("div", { class: "campo" }, el("label", { for: "edit-valor" }, c.rotulo), n);
    } else if (c.tipo === "texto_curto") {
      var tc = el("input", { id: "edit-valor", type: "text", maxlength: "40", "data-foco": "1", oninput: function () { estado.rascunhoValor = tc.value; } });
      tc.value = estado.rascunhoValor;
      corpo = el("div", { class: "campo" }, el("label", { for: "edit-valor" }, c.rotulo), tc);
    } else {
      var area = el("textarea", { id: "edit-valor", rows: "6", maxlength: "1500", "data-foco": "1",
        placeholder: "Texto seu, sobre a ave. Ele aparece na ficha como Descrição.",
        oninput: function () { estado.rascunhoValor = area.value; cont.textContent = area.value.length + " / 1500"; } });
      area.value = estado.rascunhoValor;
      var cont = el("div", { class: "contador", texto: area.value.length + " / 1500" });
      corpo = el("div", { class: "campo" }, el("label", { for: "edit-valor" }, c.rotulo), area, cont,
        c.sugestao ? el("div", { class: "botoes" },
          el("p", { class: "restantes", texto: "O texto abaixo parte do resumo gerado por IA; edite o que quiser e salve." }),
          el("button", { class: "link-botao", type: "button", onclick: function () { estado.rascunhoValor = c.sugestao; desenhar(); } }, "Recomeçar do texto gerado")) : null);
    }
    var motivo = el("input", { id: "edit-motivo", type: "text", maxlength: "300", placeholder: "Motivo (opcional)", oninput: function () { estado.rascunhoMotivo = motivo.value; } });
    motivo.value = estado.rascunhoMotivo;
    return el("form", { class: "editor", onsubmit: function (ev) { ev.preventDefault(); salvarCampo(c, false); } },
      corpo,
      el("div", { class: "campo" }, el("label", { for: "edit-motivo" }, "Motivo da correção"), motivo),
      el("div", { class: "botoes" },
        el("button", { class: "botao botao-pequeno", type: "submit" }, "Salvar"),
        el("button", { class: "botao-contorno", type: "button", onclick: function () { estado.campoAberto = null; desenhar(); } }, "Cancelar"),
        c.tipo !== "texto_longo" && c.tipo !== "fotos" ? el("button", { class: "link-botao", type: "button", onclick: function () { salvarCampo(c, true); } }, "Remover da ficha") : null,
        c.manual ? el("button", { class: "link-botao", type: "button", onclick: function () { voltarAoAutomatico(c); } }, "Voltar ao valor das fontes") : null));
  }

  function painelCuradoria() {
    if (estado.papel !== "curadoria") return null;
    var aberto = estado.editando;
    var topo = el("div", { class: "curadoria-topo" },
      el("div", {}, el("b", { texto: "Curadoria" }), el("span", { class: "restantes", texto: " Corrija os dados desta ave; a correção vale na ficha e na busca e sobrevive às reconstruções da base." })),
      el("button", { class: "botao-contorno", type: "button", "aria-expanded": aberto ? "true" : "false",
        onclick: function () { estado.editando = !estado.editando; estado.campoAberto = null; estado.avisoCuradoria = null; if (estado.editando && !estado.edicao) carregarEdicao(); else desenhar(); } },
        aberto ? "Fechar edição" : "Editar ficha"));
    if (!aberto) return el("section", { class: "curadoria" }, topo);
    var aviso = estado.avisoCuradoria
      ? el("div", { class: estado.avisoCuradoria.erro ? "erro" : "confirmada", role: estado.avisoCuradoria.erro ? "alert" : "status" }, estado.avisoCuradoria.texto)
      : null;
    var linhas = (estado.edicao ? estado.edicao.campos : []).map(function (c) {
      var abertoAqui = estado.campoAberto === c.caminho;
      return el("div", { class: "linha-campo" },
        el("div", { class: "linha-topo" },
          el("div", {},
            el("b", { texto: c.rotulo }),
            c.manual ? el("span", { class: "selo-manual", title: "Por " + c.manual.por + " em " + c.manual.em + (c.manual.motivo ? ": " + c.manual.motivo : ""), texto: "manual" }) : null,
            el("p", { class: "valor-campo", texto: c.tipo === "texto_longo" ? (c.valor ? (c.valor.length > 140 ? c.valor.slice(0, 140) + "..." : c.valor) : (c.sugestao ? "Resumo gerado por IA (ainda sem texto da curadoria)" : "sem texto")) : textoDoValor(c) }),
            c.manual && c.automatico !== null && c.automatico !== undefined ? el("p", { class: "restantes", texto: "Das fontes: " + textoDoValor({ valor: c.automatico, tipo: c.tipo, opcoes: c.opcoes }) }) : null),
          abertoAqui ? null : el("button", { class: "botao-contorno botao-mini", type: "button", onclick: function () { abrirCampo(c); } }, "Editar")),
        abertoAqui ? editorDoCampo(c) : null);
    });
    return el("section", { class: "curadoria" }, topo, aviso, estado.edicao ? el("div", { class: "campos-curadoria" }, linhas) : el("p", { class: "restantes", texto: "Carregando os campos..." }));
  }

  // -- chat da espécie (A5.7) ----------------------------------------------------

  function perguntarSobre(speciesId, texto) {
    var c = estado.chat;
    texto = (texto || "").trim();
    if (!c || c.ocupado || !texto) return;
    var historico = c.trocas.filter(function (t) { return t.tipo; })
      .map(function (t) { return t.pergunta; }).slice(-HISTORICO_CHAT);
    var troca = { pergunta: texto, tipo: null, texto: "", fontes: [] };
    c.trocas.push(troca);
    c.ocupado = true; c.erro = null; c.rascunho = ""; c.rolagem = null;
    desenhar();
    api("POST", "/api/especies/" + encodeURIComponent(speciesId) + "/perguntas", { texto: texto, historico: historico })
      .then(function (r) {
        troca.tipo = r.tipo; troca.texto = r.texto; troca.fontes = r.fontes || [];
        c.rolagem = null; // a resposta nova aparece
      })
      .catch(function (e) {
        c.trocas.pop(); // a pergunta volta para a caixa, para tentar de novo
        c.rascunho = texto;
        c.erro = e.message;
      })
      .then(function () {
        c.ocupado = false;
        if (estado.chat === c) desenhar();
      });
  }

  // Os artigos da Wikipedia usados nas respostas do chat, sem repetir: vão para as Fontes do fim
  // da página (a CC BY-SA pede a atribuição), não para baixo de cada resposta.
  function artigosDoChat(d) {
    var c = estado.chat, vistos = {}, lista = [];
    if (!c || c.species_id !== d.species_id) return lista;
    c.trocas.forEach(function (t) {
      (t.fontes || []).forEach(function (f) {
        if (f.licenca && f.link && !vistos[f.link]) { vistos[f.link] = true; lista.push(f); }
      });
    });
    return lista;
  }

  // O chat fica num painel: encostado à direita no computador (por cima da ficha, sem bloquear a
  // página) e em tela cheia no celular. Abre por um botão fixo no canto, nunca sozinho.
  function celular() {
    return window.matchMedia && window.matchMedia("(max-width: 600px)").matches;
  }

  function abrirChat(aberto) {
    estado.chatAberto = aberto;
    estado.focoChat = aberto ? "pergunta-especie" : "abrir-chat";
    desenhar();
  }

  function botaoChat(d) {
    var c = estado.chat;
    if (!d.chat || !c || c.species_id !== d.species_id || estado.chatAberto) return null;
    return el("button", { class: "botao-chat", id: "abrir-chat", type: "button", "aria-haspopup": "dialog",
      onclick: function () { abrirChat(true); } },
      icone(["M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"], 20),
      c.trocas.length ? "Continuar as perguntas" : "Perguntar sobre esta ave");
  }

  function painelChat(d) {
    var c = estado.chat;
    if (!d.chat || !c || c.species_id !== d.species_id || !estado.chatAberto) return null;
    var campo = el("input", {
      id: "pergunta-especie", type: "text", maxlength: String(LIMITE_PERGUNTA), autocomplete: "off",
      placeholder: "Escreva sua pergunta", "aria-label": "Sua pergunta sobre " + d.nome,
      oninput: function () { c.rascunho = campo.value; },
    });
    campo.value = c.rascunho;
    var form = el("form", { class: "chat-form", onsubmit: function (ev) { ev.preventDefault(); perguntarSobre(d.species_id, campo.value); } },
      campo,
      el("button", { class: "botao botao-pequeno", type: "submit", disabled: c.ocupado }, c.ocupado ? "Pensando..." : "Perguntar"));
    var prontas = c.trocas.length ? null : el("div", { class: "exemplos" }, PERGUNTAS_PRONTAS.map(function (p) {
      return el("button", { class: "opcao", type: "button", disabled: c.ocupado, onclick: function () { perguntarSobre(d.species_id, p); } }, p);
    }));
    var trocas = el("ol", { class: "trocas-chat", "aria-live": "polite" }, c.trocas.map(function (t) {
      return el("li", {},
        el("p", { class: "pergunta-chat", texto: t.pergunta }),
        t.tipo === null ? el("p", { class: "resposta-chat espera", texto: "Consultando as fontes..." })
          : el("p", { class: "resposta-chat" + (t.tipo === "resposta" ? "" : " neutra"), texto: t.texto }));
    }));
    var mensagens = el("div", { class: "mensagens-chat" },
      el("p", { class: "restantes", texto: "Respostas geradas por IA a partir das fontes da ave; podem ter erros." }),
      trocas, prontas);
    mensagens.addEventListener("scroll", function () { c.rolagem = mensagens.scrollTop; });
    var fechar = el("button", { class: "fechar-chat", type: "button", "aria-label": "Fechar as perguntas",
      onclick: function () { abrirChat(false); } }, icone(["M6 6l12 12", "M18 6 6 18"], 20));
    var painel = el("aside", { class: "painel-chat", role: "dialog", "aria-modal": celular() ? "true" : "false",
      "aria-labelledby": "titulo-chat" },
      el("header", {},
        el("div", {}, el("h2", { id: "titulo-chat", texto: d.nome }), el("span", { class: "restantes", texto: "Perguntas sobre esta ave" })),
        fechar),
      mensagens,
      c.erro ? el("p", { class: "erro-chat", role: "alert", texto: c.erro }) : null,
      form);
    painel.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") { ev.preventDefault(); abrirChat(false); return; }
      if (ev.key !== "Tab" || !celular()) return; // no celular o painel é a tela: o Tab não sai dele
      var focaveis = Array.prototype.filter.call(painel.querySelectorAll("button, input, a[href]"), function (x) { return !x.disabled; });
      var primeiro = focaveis[0], ultimo = focaveis[focaveis.length - 1];
      if (ev.shiftKey && document.activeElement === primeiro) { ev.preventDefault(); ultimo.focus(); }
      else if (!ev.shiftKey && document.activeElement === ultimo) { ev.preventDefault(); primeiro.focus(); }
    });
    // o painel é novo a cada desenhar(): volta para a rolagem em que estava, ou para a última troca
    requestAnimationFrame(function () {
      mensagens.scrollTop = c.rolagem === null || c.rolagem === undefined ? mensagens.scrollHeight : c.rolagem;
    });
    return painel;
  }

  // -- galeria da ficha: uma imagem grande, miniaturas e um crédito só ----------------
  // As fotos e, por último, a ilustração. Passa com o dedo (scroll-snap), pelas setas, pelo
  // teclado ou pelas miniaturas; nunca sozinha. Trocar de imagem só mexe na galeria, sem
  // redesenhar a página; depois de um desenhar(), a posição volta para a imagem em que estava.

  function imagensDaFicha(d) {
    var lista = (d.fotos || []).map(function (f, i) {
      return { url: f.url, alt: d.nome + ", foto " + (i + 1), credito: [link(f.link, f.credito)] };
    });
    if (d.ilustracao) {
      lista.push({ url: d.ilustracao.url, alt: "Ilustração de " + d.nome, ilustracao: true,
        credito: [d.ilustracao.rotulo + " · ", link(d.ilustracao.link, "fonte")] });
    }
    return lista;
  }

  function link(href, rotulo) {
    return el("a", { href: href, target: "_blank", rel: "noopener noreferrer" }, rotulo);
  }

  function galeria(d) {
    var imagens = imagensDaFicha(d);
    if (!imagens.length) return null;
    var n = imagens.length;
    var atual = Math.min(estado.fotoAtual || 0, n - 1);
    var trilho = el("div", { class: "trilho", tabindex: "0", "aria-label": "Imagens da ave; use as setas para passar" },
      imagens.map(function (im, i) {
        return el("figure", { class: "slide" + (im.ilustracao ? " ilustracao" : ""), "aria-label": (i + 1) + " de " + n },
          el("img", { src: im.url, alt: im.alt, loading: i ? "lazy" : "eager", referrerpolicy: "no-referrer" }),
          im.ilustracao ? el("span", { class: "selo-ilustracao", texto: "Ilustração (IA)" }) : null);
      }));
    var contador = el("span", { class: "contador-galeria", "aria-live": "polite" });
    var credito = el("p", { class: "credito-galeria" });
    var anterior = el("button", { class: "seta-galeria anterior", type: "button", "aria-label": "Imagem anterior", onclick: function () { ir(atual - 1); } }, icone(VOLTAR, 22));
    var proxima = el("button", { class: "seta-galeria proxima", type: "button", "aria-label": "Próxima imagem", onclick: function () { ir(atual + 1); } }, icone(SETA, 22));
    var miniaturas = n > 1 ? el("div", { class: "miniaturas-galeria" }, imagens.map(function (im, i) {
      return el("button", { type: "button", class: "miniatura-galeria", "aria-label": im.ilustracao ? "Ver a ilustração" : "Ver a foto " + (i + 1),
        onclick: function () { ir(i); } }, el("img", { src: im.url, alt: "", loading: "lazy", referrerpolicy: "no-referrer" }));
    })) : null;

    function mostrar(i) {
      atual = i; estado.fotoAtual = i;
      contador.textContent = (i + 1) + " de " + n;
      credito.replaceChildren.apply(credito, imagens[i].credito);
      anterior.disabled = i === 0; proxima.disabled = i === n - 1;
      if (miniaturas) Array.prototype.forEach.call(miniaturas.children, function (b, j) {
        if (j === i) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
      });
    }
    function ir(i) {
      i = Math.max(0, Math.min(n - 1, i));
      var calmo = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      trilho.scrollTo({ left: i * trilho.clientWidth, behavior: calmo ? "auto" : "smooth" });
      mostrar(i);
    }
    trilho.addEventListener("scroll", function () {
      var i = Math.round(trilho.scrollLeft / Math.max(1, trilho.clientWidth));
      if (i !== atual && i >= 0 && i < n) mostrar(i);
    });
    trilho.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowRight") { ev.preventDefault(); ir(atual + 1); }
      else if (ev.key === "ArrowLeft") { ev.preventDefault(); ir(atual - 1); }
    });
    // o elemento é novo a cada desenhar(): volta para a imagem em que a pessoa estava
    if (atual) requestAnimationFrame(function () { trilho.scrollLeft = atual * trilho.clientWidth; });
    var palco = el("div", { class: "palco" }, trilho,
      n > 1 ? [anterior, proxima, contador] : null);
    mostrar(atual);
    return el("section", { class: "galeria", "aria-label": "Fotos e ilustração" }, palco, credito, miniaturas);
  }

  function telaDetalhe() {
    var d = estado.detalhe;
    var v = estado.visao;
    var deFila = estado.origem === "fila";
    var deRetrato = estado.origem === "retrato";
    var deExplorar = estado.origem === "explorar" || deFila || deRetrato; // fora da conversa
    var confirmada = !deExplorar && v && v.confirmada && v.confirmada.species_id === d.species_id;
    var itens = function (lista) {
      var dl = el("dl", { class: "lista" });
      lista.forEach(function (i) { dl.appendChild(el("dt", { texto: i.rotulo })); dl.appendChild(el("dd", { texto: i.valor })); });
      return dl;
    };
    var fotos = galeria(d);
    var anterior = estado.vindoDe[estado.vindoDe.length - 1];
    var voltarTexto = anterior ? "Voltar para " + anterior.nome
      : deFila ? "Voltar para a fila de revisão" : deRetrato ? "Voltar para o retrato" : deExplorar ? "Voltar para Explorar aves" : v && v.etapa === "confirmacao" ? "Voltar para as candidatas" : v && v.etapa === "fim" ? "Voltar" : "Voltar para o início"; // 05/12: aberta pelo link, sem candidatas, dizia "candidatas"
    var voltar = function () {
      if (anterior) location.hash = "especie/" + encodeURIComponent(anterior.species_id);
      else location.hash = deFila ? "revisao" : deRetrato ? "retrato" : deExplorar ? estado.hashExplorar || "explorar" : "";
    };
    // A5.1: as vizinhas com o que as separa; o nome abre a ficha dela para comparar as fotos
    var confusoes = (d.confusoes || []).length
      ? el("div", { class: "confusoes" }, el("h2", { texto: "Pode ser confundido com" }),
          el("ul", {}, d.confusoes.map(function (c) {
            return el("li", {},
              el("a", { href: "#especie/" + encodeURIComponent(c.species_id), onclick: function () {
                estado.vindoDe.push({ species_id: d.species_id, nome: d.nome });
              } }, c.nome),
              ", que " + c.diferenca);
          })))
      : null;
    var candidata = !deExplorar && v && v.etapa === "confirmacao"
      ? (v.candidatas || []).find(function (c) { return c.species_id === d.species_id; })
      : null;
    var escolher = function () {
      history.replaceState(null, "", location.pathname); // sai do #especie sem passar pelo hashchange
      enviar(String(candidata.numero));
    };
    var botoesTopo = candidata
      ? el("div", { class: "botoes" },
          el("button", { class: "botao", type: "button", onclick: escolher }, "É essa"),
          el("button", { class: "botao-contorno botao-alto", type: "button", onclick: function () { location.hash = ""; } }, "Ver as outras candidatas"))
      : deRetrato && window.AvesRetrato && window.AvesRetrato.naLista(d.species_id)
        ? el("div", { class: "botoes" },
            el("button", { class: "botao", type: "button", onclick: function () {
              window.AvesRetrato.confirmar(d.species_id).then(function () { location.hash = "retrato"; });
            } }, "É essa"),
            el("button", { class: "botao-contorno botao-alto", type: "button", onclick: function () { location.hash = "retrato"; } }, "Ver as outras candidatas"))
      : deExplorar && !deRetrato ? el("button", { class: "botao-contorno botao-alto", type: "button", onclick: novaConversa }, "Identificar uma ave") : null;
    // V3: a ordem do template (Descrição, Como reconhecer, Comportamento, Voz, Pode ser confundido)
    var texto = function (x) {
      return el("div", {}, el("h2", { texto: x.titulo }), el("p", { class: "descricao", texto: x.texto }));
    };
    var textos = d.textos || [];
    var primeiro = textos.filter(function (x) { return x.chave === "descricao"; }).map(texto);
    var demais = textos.filter(function (x) { return x.chave !== "descricao"; }).map(texto);
    // V9: Como reconhecer numa grade de 2 colunas, com uma linha acima de cada item
    // Com muitos itens, só os primeiros, e um botão para ver o resto (como na Anambé-branco-de-rabo-preto)
    var todos = d.como_reconhecer;
    var resumido = todos.length > LIMITE_RECONHECER + 1 && !estado.reconhecerAberto;
    var visiveis = resumido ? todos.slice(0, LIMITE_RECONHECER) : todos;
    var reconhecer = todos.length
      ? el("div", {}, el("h2", { texto: "Como reconhecer" }),
          el("dl", { class: "reconhecer", id: "lista-reconhecer" }, visiveis.map(function (i) {
            return el("div", {}, el("dt", { texto: i.rotulo }), el("dd", { texto: i.valor }));
          })),
          todos.length > LIMITE_RECONHECER + 1
            ? el("button", { class: "link-botao ver-mais", type: "button", id: "ver-mais-reconhecer",
                "aria-expanded": String(!resumido), "aria-controls": "lista-reconhecer",
                onclick: function () { estado.reconhecerAberto = resumido; desenhar(); } },
                resumido ? "Ver mais " + (todos.length - LIMITE_RECONHECER) + (todos.length - LIMITE_RECONHECER === 1 ? " item" : " itens") : "Ver menos")
            : null)
      : null;
    var cabecaDeNomes = el("span", { class: "cient" },
      d.nome_cientifico + (d.familia ? ", da família " + d.familia : "") + (d.nome_en ? " · em inglês, " + d.nome_en : ""));
    return el("div", { class: "detalhe" },
      el("button", { class: "link-botao voltar", type: "button", onclick: voltar },
        icone(VOLTAR, 18), voltarTexto),
      confirmada ? el("div", { class: "confirmada" }, icone(["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "m8 12 3 3 5-6"], 24),
        el("span", { texto: "Identificação confirmada: " + d.nome + "." }),
        el("button", { class: "botao-branco", type: "button", onclick: novaConversa }, "Identificar outra ave")) : null,
      blocoErro(),
      painelRevisao(),
      painelCuradoria(),
      painelTextoWa(),
      el("section", { class: "topo" },
        el("div", { class: "nome" },
          candidata ? el("span", { class: "selo-candidata", texto: candidata.numero + "ª de " + v.candidatas.length + " candidatas" }) : null,
          el("h1", { texto: d.nome }), cabecaDeNomes),
        botoesTopo),
      fotos,
      el("div", { class: "colunas" },
        el("section", {}, primeiro, reconhecer, demais, confusoes),
        el("aside", {}, secaoMapa(d),
          el("div", { class: "ficha-itens" }, el("h2", { texto: "Ficha" }), d.ficha.length ? itens(d.ficha) : el("p", { texto: "Sem dados na ficha." })))),
      secaoFontes(d),
      botaoChat(d),
      painelChat(d)
    );
  }

  // Todas as fontes da ficha num lugar só, no fim da página (as fotos levam o crédito embaixo).
  function secaoFontes(d) {
    var link = function (href, rotulo) {
      return el("a", { href: href, target: "_blank", rel: "noopener noreferrer" }, rotulo);
    };
    var textos = d.textos || [];
    var daIa = textos.some(function (x) { return x.origem !== "manual"; });
    var daEquipe = textos.some(function (x) { return x.origem === "manual"; });
    var artigos = artigosDoChat(d);
    return el("section", { class: "fontes" }, el("h2", { texto: "Fontes" }),
      el("ul", {},
        textos.length ? el("li", {},
          daIa ? ["Textos resumidos por IA a partir do ", d.url_wikiaves ? link(d.url_wikiaves, "WikiAves") : "WikiAves"] : "Textos",
          daEquipe ? (daIa ? "; alguns escritos pela equipe" : " escritos pela equipe") : null, ".") : null,
        el("li", { texto: "Medidas, dieta, nomes e taxonomia: AVONET, BIRDBASE, CBRO e eBird." }),
        d.ocorrencia ? el("li", {}, "Mapa: listas do eBird de 2016 a 2025 (", link(d.ocorrencia.link, "GBIF"), ") e IBGE.") : null,
        artigos.length ? el("li", {}, "Perguntas: ", artigos.map(function (f, i) {
          return [i ? ", " : "", link(f.link, "Wikipedia, “" + f.titulo + "”"), f.aviso ? " (" + f.aviso + ")" : ""];
        }), ", ", link(artigos[0].licenca_link, artigos[0].licenca), ".") : null),
      el("p", {}, link("/creditos", "Créditos e licenças")));
  }

  // -- explorar aves ------------------------------------------------------------

  function semAcento(s) {
    return s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  }

  // O filtro do Explorar no endereço (#explorar/<ordem>/<família>), pelos nomes populares em slug:
  // dá para guardar ou mandar o link, e o voltar do navegador desfaz o filtro (05/12).
  function slug(s) {
    return semAcento(s || "").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  }

  var NOMES_UF = {
    AC: "Acre", AL: "Alagoas", AM: "Amazonas", AP: "Amapá", BA: "Bahia", CE: "Ceará", DF: "Distrito Federal",
    ES: "Espírito Santo", GO: "Goiás", MA: "Maranhão", MG: "Minas Gerais", MS: "Mato Grosso do Sul",
    MT: "Mato Grosso", PA: "Pará", PB: "Paraíba", PE: "Pernambuco", PI: "Piauí", PR: "Paraná",
    RJ: "Rio de Janeiro", RN: "Rio Grande do Norte", RO: "Rondônia", RR: "Roraima", RS: "Rio Grande do Sul",
    SC: "Santa Catarina", SE: "Sergipe", SP: "São Paulo", TO: "Tocantins",
  };

  // O "Onde" no endereço: ?uf=MG ou ?cidade=<geocódigo>; a cidade conta pela região imediata dela
  function consultaOnde(param) {
    if (!param) return "";
    return param.uf ? "?uf=" + param.uf : "?cidade=" + param.cidade;
  }

  function ondeDaConsulta(consulta) {
    var m = /^uf=([A-Za-z]{2})$/.exec(consulta || "") || null;
    if (m) return { uf: m[1].toUpperCase() };
    m = /^cidade=(\d{7})$/.exec(consulta || "");
    return m ? { cidade: m[1] } : null;
  }

  function rotuloOnde(onde) {
    if (!onde) return "";
    var l = onde.lugar;
    return l.tipo === "uf" ? NOMES_UF[l.uf] || l.uf : l.nome + " (" + l.uf + ") e região";
  }

  function carregarOnde(param) {
    if (!param) { estado.onde = null; return Promise.resolve(); }
    if (estado.onde && consultaOnde(estado.onde.param) === consultaOnde(param)) return Promise.resolve();
    var q = param.uf ? "uf=" + encodeURIComponent(param.uf) : "geocodigo=" + encodeURIComponent(param.cidade);
    return api("GET", "/api/onde?" + q).then(function (r) {
      r.param = param;
      estado.onde = r;
    }).catch(function (e) {
      estado.onde = null;
      estado.ondeUI.aviso = e.message;
    });
  }

  function hashDoFiltro(ordem, familia, onde) {
    var sufixo = consultaOnde(onde === undefined ? estado.onde && estado.onde.param : onde);

    var cat = estado.catalogo || [];
    var achar = function (campo, valor, popular) {
      for (var i = 0; i < cat.length; i++) if (cat[i][campo] === valor) return slug(cat[i][popular] || valor);
      return slug(valor);
    };
    if (!ordem) return "explorar" + sufixo;
    return "explorar/" + achar("ordem", ordem, "ordem_popular") + (familia ? "/" + achar("familia", familia, "familia_popular") : "") + sufixo;
  }

  function filtroDoHash(partes) {
    estado.ordem = null; estado.familia = null;
    (estado.catalogo || []).some(function (e) {
      if (slug(e.ordem_popular || e.ordem) !== partes[0]) return false;
      estado.ordem = e.ordem;
      return true;
    });
    if (estado.ordem && partes[1]) {
      (estado.catalogo || []).some(function (e) {
        if (e.ordem !== estado.ordem || slug(e.familia_popular || e.familia) !== partes[1]) return false;
        estado.familia = e.familia;
        return true;
      });
    }
    if (estado.ordem) estado.ordensAbertas[estado.ordem] = true;
  }

  // Nomes parecidos para a busca sem resultado ("bentivi" → bem-te-vi): a distância de edição entre
  // o termo e o nome sem espaços nem hífens (inteiro, o começo dele e cada palavra), de 0 a 1.
  function distancia(a, b) {
    var linha = [];
    for (var j = 0; j <= b.length; j++) linha[j] = j;
    for (var i = 1; i <= a.length; i++) {
      var diag = linha[0];
      linha[0] = i;
      for (var k = 1; k <= b.length; k++) {
        var tmp = linha[k];
        linha[k] = Math.min(linha[k] + 1, linha[k - 1] + 1, diag + (a[i - 1] === b[k - 1] ? 0 : 1));
        diag = tmp;
      }
    }
    return linha[b.length];
  }

  function parecidas(termo, catalogo, quantas) {
    var t = termo.replace(/[^a-z0-9]/g, "");
    if (t.length < 3) return [];
    var nota = function (a) { return a ? 1 - distancia(t, a) / Math.max(t.length, a.length) : 0; };
    return catalogo.map(function (e) {
      var nome = semAcento(e.nome), compacto = nome.replace(/[^a-z0-9]/g, "");
      var melhor = Math.max(nota(compacto), nota(compacto.slice(0, t.length)));
      nome.split(/[^a-z0-9]+/).forEach(function (p) { if (p.length >= 3) melhor = Math.max(melhor, nota(p)); });
      return { e: e, nota: melhor };
    }).filter(function (x) { return x.nota >= 0.7; })
      .sort(function (a, b) { return b.nota - a.nota || a.e.nome.length - b.e.nome.length; })
      .slice(0, quantas).map(function (x) { return x.e; })
      // entre as parecidas, as mais vistas na região primeiro: "bentivi" sugere o bem-te-vi antes dos bentevizinhos
      .sort(function (a, b) { return (b.frequencia || 0) - (a.frequencia || 0); });
  }

  function telaExplorar() {
    var todas = estado.catalogo || [];
    var termo = semAcento(estado.busca.trim());
    var passaBusca = function (e) {
      // sem espaços nem hífens dos dois lados: "picapau" acha o pica-pau, "bem te vi" o bem-te-vi
      var compacto = termo.replace(/[^a-z0-9]/g, "");
      return !termo || semAcento(e.nome).indexOf(termo) !== -1 || semAcento(e.nome_cientifico).indexOf(termo) !== -1
        || (compacto.length >= 3 && semAcento(e.nome).replace(/[^a-z0-9]/g, "").indexOf(compacto) !== -1);
    };
    var freqOnde = estado.onde ? estado.onde.frequencias : null;
    var base = todas.filter(function (e) { return passaBusca(e) && (!freqOnde || freqOnde[e.species_id] !== undefined); }); // os totais da lateral respeitam a busca e o lugar
    // A lateral (05/12): ordem > família, pelos nomes populares (config/familias.yaml), da maior
    // para a menor. Uma ordem com uma família só não abre: a família repetiria a ordem.
    var porOrdem = {};
    base.forEach(function (e) {
      var o = porOrdem[e.ordem] || (porOrdem[e.ordem] = { ordem: e.ordem, popular: e.ordem_popular || "Outras", total: 0, familias: {} });
      o.total++;
      var f = o.familias[e.familia] || (o.familias[e.familia] = { familia: e.familia, popular: e.familia_popular, total: 0 });
      f.total++;
    });
    var porTotal = function (a, b) { return b.total - a.total || a.popular.localeCompare(b.popular, "pt-BR"); };
    var ordens = Object.keys(porOrdem).map(function (k) {
      var o = porOrdem[k];
      o.lista = Object.keys(o.familias).map(function (f) { return o.familias[f]; }).sort(porTotal);
      return o;
    }).sort(porTotal);
    var lista = base.filter(function (e) {
      return (!estado.ordem || e.ordem === estado.ordem) && (!estado.familia || e.familia === estado.familia);
    });
    // "Mais vistas": a fração das listas do eBird da região que registram a ave; sem dado, no fim
    var temFrequencia = !!freqOnde || todas.some(function (e) { return e.frequencia !== null && e.frequencia !== undefined; });
    var porVistas = temFrequencia && estado.ordenar === "vistas";
    var frequenciaDe = function (e) { var f = freqOnde ? freqOnde[e.species_id] : e.frequencia; return f === undefined ? null : f; };
    if (porVistas) {
      lista = lista.slice().sort(function (a, b) {
        var fa = frequenciaDe(a) === null ? -1 : frequenciaDe(a);
        var fb = frequenciaDe(b) === null ? -1 : frequenciaDe(b);
        return fb - fa || a.nome.localeCompare(b.nome, "pt-BR");
      });
    }
    // o grupo pode não ter nenhuma ave com a busca (e não estar na lateral): o nome vem do catálogo
    var doCatalogo = function (campo, valor, popular) {
      for (var i = 0; i < todas.length; i++) if (todas[i][campo] === valor) return todas[i][popular] || valor;
      return valor;
    };
    var titulo = estado.familia ? doCatalogo("familia", estado.familia, "familia_popular")
      : estado.ordem ? doCatalogo("ordem", estado.ordem, "ordem_popular") : null;

    var campo = el("input", {
      id: "busca", type: "text", placeholder: "Bem-te-vi ou Pitangus", autocomplete: "off", maxlength: "60",
      oninput: function () { estado.busca = campo.value; desenhar(); },
    });
    campo.value = estado.busca;
    var escolher = function (ordem, familia) {
      if (ordem) estado.ordensAbertas[ordem] = true;
      estado.lateralAberta = false; // no celular, a lista aparece logo depois da escolha
      estado.rolarParaLista = celular();
      location.hash = hashDoFiltro(ordem, familia); // o hashchange aplica o filtro e desenha
    };
    var item = function (classe, rotulo, total, ativo, aoClicar) {
      return el("button", { class: classe, type: "button", "aria-pressed": ativo ? "true" : "false", onclick: aoClicar },
        el("span", { class: "rotulo", texto: rotulo }), el("span", { class: "total", texto: String(total) }));
    };
    var arvore = el("ul", { class: "arvore", role: "list" },
      el("li", {}, item("grupo-todas", "Todas as aves", base.length, !estado.ordem, function () { escolher(null, null); })),
      ordens.map(function (o) {
        var varias = o.lista.length > 1;
        var aberta = varias && !!estado.ordensAbertas[o.ordem];
        var idSub = "fam-" + o.ordem;
        return el("li", {},
          el("div", { class: "linha-ordem" },
            item("grupo-ordem", o.popular, o.total, estado.ordem === o.ordem && !estado.familia, function () { escolher(o.ordem, null); }),
            varias
              ? el("button", { class: "abrir-ordem", type: "button", "aria-expanded": aberta ? "true" : "false", "aria-controls": idSub,
                  "aria-label": (aberta ? "Esconder" : "Mostrar") + " as famílias de " + o.popular,
                  onclick: function () { estado.ordensAbertas[o.ordem] = !aberta; desenhar(); } },
                  el("span", { "aria-hidden": "true", texto: aberta ? "−" : "+" }))
              : el("span", { class: "abrir-ordem", "aria-hidden": "true" })), // alinha os totais
          aberta
            ? el("ul", { class: "familias", id: idSub, role: "list" }, o.lista.map(function (f) {
                return el("li", {}, item("grupo-familia", f.popular, f.total, estado.familia === f.familia, function () { escolher(o.ordem, f.familia); }));
              }))
            : null);
      }));
    // "Onde" (05/12): o estado ou a cidade (pela região imediata dela, como o mapa da ficha)
    var escolherOnde = function (param) {
      estado.ondeUI = { cidade: "", opcoes: [], sugestoes: [], aviso: null, ocupado: false };
      if (param) estado.ordenar = "vistas"; // num lugar, as mais vistas ali primeiro
      estado.lateralAberta = false;
      estado.rolarParaLista = celular();
      location.hash = hashDoFiltro(estado.ordem, estado.familia, param);
    };
    var blocoOnde = function () {
      if (!estado.escopo || !estado.escopo.lugar) return null; // o servidor sem a tabela dos municípios
      var ui = estado.ondeUI;
      var titulo = el("h2", { class: "lateral-titulo onde-titulo", texto: "Onde" }); // aparece também no celular
      // o formulário fica sempre à vista (05/12: escolhido o estado, não dava para digitar a cidade);
      // o estado escolhido limita a busca da cidade
      var ufAtual = estado.onde ? estado.onde.lugar.uf : "";
      var atual = estado.onde
        ? el("div", { class: "onde-atual" },
            el("span", { texto: rotuloOnde(estado.onde) }),
            el("button", { class: "link-botao", type: "button", "aria-label": "Tirar o filtro de lugar", onclick: function () { escolherOnde(null); } }, "Tirar"))
        : null;
      var uf = el("select", { id: "onde-uf", "aria-label": "Estado",
          onchange: function () { escolherOnde(uf.value ? { uf: uf.value } : null); } }, // o estado vale na hora
        el("option", { value: "" }, "Todo o Brasil"),
        Object.keys(NOMES_UF).sort(function (a, b) { return NOMES_UF[a].localeCompare(NOMES_UF[b], "pt-BR"); })
          .map(function (k) { return el("option", { value: k, selected: k === ufAtual ? "" : null }, NOMES_UF[k]); }));
      var campo = el("input", { id: "onde-cidade", type: "text", placeholder: ufAtual ? "Cidade (" + ufAtual + ")" : "Cidade", autocomplete: "off", maxlength: "80",
        "aria-label": "Cidade", role: "combobox", "aria-autocomplete": "list", "aria-expanded": "false",
        "aria-controls": "onde-lista",
        oninput: function () { ui.cidade = campo.value; pedirOpcoes(); },
        onkeydown: function (ev) {
          var n = completar.itens.length;
          if (ev.key === "ArrowDown" && n) { ev.preventDefault(); marcar((completar.ativo + 1) % n); }
          else if (ev.key === "ArrowUp" && n) { ev.preventDefault(); marcar((completar.ativo - 1 + n) % n); }
          else if (ev.key === "Escape") { fecharOpcoes(); }
          else if (ev.key === "Enter") {
            ev.preventDefault();
            if (completar.ativo >= 0) escolherOnde({ cidade: completar.itens[completar.ativo].geocodigo });
            else buscarCidade();
          }
        },
        onblur: function () { setTimeout(fecharOpcoes, 150); } }); // o clique na opção chega antes
      campo.value = ui.cidade;
      // As opções enquanto a pessoa digita (05/12): GET /api/municipios, 200 ms depois da última
      // tecla; a lista é trocada sem redesenhar a página, para o campo não perder o foco.
      var lista = el("ul", { id: "onde-lista", class: "onde-lista", role: "listbox", hidden: "" });
      var completar = { itens: [], ativo: -1, espera: null, pedido: 0 };
      var fecharOpcoes = function () {
        completar.itens = []; completar.ativo = -1;
        lista.hidden = true; lista.replaceChildren();
        campo.setAttribute("aria-expanded", "false"); campo.removeAttribute("aria-activedescendant");
      };
      var marcar = function (i) {
        completar.ativo = i;
        Array.prototype.forEach.call(lista.children, function (li, k) { li.setAttribute("aria-selected", k === i ? "true" : "false"); });
        campo.setAttribute("aria-activedescendant", "onde-op-" + i);
      };
      var mostrarOpcoes = function (itens) {
        completar.itens = itens; completar.ativo = -1;
        lista.replaceChildren.apply(lista, itens.map(function (m, i) {
          return el("li", { id: "onde-op-" + i, role: "option", "aria-selected": "false",
            onmousedown: function (ev) { ev.preventDefault(); escolherOnde({ cidade: m.geocodigo }); } },
            el("span", { texto: m.nome }), el("span", { class: "uf", texto: m.uf }));
        }));
        lista.hidden = !itens.length;
        campo.setAttribute("aria-expanded", itens.length ? "true" : "false");
      };
      var pedirOpcoes = function () {
        clearTimeout(completar.espera);
        var texto = campo.value.trim();
        if (texto.length < 2) { fecharOpcoes(); return; }
        completar.espera = setTimeout(function () {
          var meu = ++completar.pedido; // só a resposta do último pedido conta
          api("GET", "/api/municipios?q=" + encodeURIComponent(texto) + (ufAtual ? "&uf=" + ufAtual : ""))
            .then(function (itens) { if (meu === completar.pedido && document.activeElement === campo) mostrarOpcoes(itens); })
            .catch(function () { if (meu === completar.pedido) fecharOpcoes(); });
        }, 200);
      };
      var buscarCidade = function () {
        var texto = campo.value.trim();
        if (!texto) return;
        ui.ocupado = true; ui.aviso = null;
        api("POST", "/api/lugar", { cidade: texto, uf: ufAtual || null }) // sem estado, homônimos viram opções
          .then(function (r) {
            ui.ocupado = false;
            if (r.municipio) return escolherOnde({ cidade: r.municipio.geocodigo });
            ui.opcoes = r.opcoes || [];
            ui.sugestoes = r.sugestoes || [];
            ui.aviso = ui.opcoes.length ? "Há mais de uma cidade com esse nome. Qual delas?"
              : ui.sugestoes.length ? "Não achei essa cidade. Você quis dizer:" : "Não achei essa cidade. Confira o nome.";
            desenhar();
          })
          .catch(function (e) { ui.ocupado = false; ui.aviso = e.message; desenhar(); });
      };
      var escolhas = ui.opcoes.length ? ui.opcoes : ui.sugestoes;
      return el("div", { class: "onde" }, titulo,
        atual || el("p", { class: "onde-ajuda", texto: "As aves com listas do eBird no estado ou na região da cidade." }),
        uf,
        el("div", { class: "onde-cidade" }, el("div", { class: "onde-campo" }, campo, lista),
          el("button", { class: "botao-contorno botao-compacto", type: "button", disabled: ui.ocupado ? "" : null, onclick: buscarCidade }, "Ver")),
        ui.aviso ? el("p", { class: "onde-aviso", role: "status", texto: ui.aviso }) : null,
        escolhas.length
          ? el("div", { class: "onde-opcoes" }, escolhas.map(function (m) {
              return el("button", { class: "chip-filtro", type: "button", onclick: function () { escolherOnde({ cidade: m.geocodigo }); } }, m.nome + " (" + m.uf + ")");
            }))
          : null);
    };
    // no computador a lateral está sempre aberta; no celular, um <details> recolhido mostra o filtro atual
    var lateral = el("details", { class: "lateral", open: !celular() || estado.lateralAberta ? "" : null,
        ontoggle: function () { if (celular()) estado.lateralAberta = lateral.open; } },
      el("summary", {}, el("span", { texto: "Filtrar por lugar e grupo" }), el("span", { class: "atual", texto: [estado.onde ? rotuloOnde(estado.onde) : null, titulo].filter(Boolean).join(" · ") || "Todas as aves" })),
      blocoOnde(),
      el("h2", { class: "lateral-titulo", texto: "Grupos de aves" }),
      arvore);
    var textoVistas = function (f) {
      var onde = estado.onde ? " em " + rotuloOnde(estado.onde) : "";
      if (f === null || f === undefined) return "Sem listas do eBird na região";
      var pct = f * 100;
      return "Em " + (pct >= 1 ? Math.round(pct) + "%" : "menos de 1%") + " das listas do eBird" + onde; // sem lugar: as da região da base
    };
    var cartoes = lista.map(function (e) {
      return el("button", { class: "cartao-especie", type: "button", onclick: function () { abrirDetalhe(e.species_id, "explorar"); } },
        el("span", { class: "miniatura" }, e.foto ? el("img", { src: e.foto.url, alt: "", loading: "lazy", referrerpolicy: "no-referrer" }) : el("span", { texto: "Sem foto" })),
        el("span", { class: "dados" },
          el("span", { class: "nome-comum", texto: e.nome }),
          el("span", { class: "cient", texto: e.nome_cientifico }),
          estado.familia ? null : el("span", { class: "familia", texto: e.familia_popular }), // com a família no filtro, ela se repetiria em todos
          porVistas ? el("span", { class: "vistas", texto: textoVistas(frequenciaDe(e)) }) : null));
    });
    var termoVisivel = estado.busca.trim();
    var limparBusca = function () { estado.busca = ""; desenhar(); var c = document.getElementById("busca"); if (c) c.focus(); };
    var sugestoes = !lista.length && termoVisivel ? parecidas(semAcento(termoVisivel), todas, 4) : [];
    var vazio = !lista.length && estado.catalogo
      ? el("div", { class: "nenhuma vazio-explorar" },
          el("div", {},
            el("b", { texto: termoVisivel
              ? "Nenhuma ave com “" + termoVisivel + "”" + (titulo ? " em " + titulo : "") + "."
              : estado.onde ? "Nenhuma ave deste grupo tem listas do eBird em " + rotuloOnde(estado.onde) + "." : "Nenhuma ave neste grupo." }),
            sugestoes.length
              ? el("div", { class: "sugestoes" }, el("span", { texto: "Você quis dizer:" }),
                  sugestoes.map(function (e) {
                    return el("button", { class: "chip-filtro", type: "button", onclick: function () {
                      estado.busca = e.nome;
                      if (estado.ordem && e.ordem !== estado.ordem) location.hash = hashDoFiltro(null, null); else desenhar();
                    } }, e.nome);
                  }))
              : el("p", { texto: "Confira o nome, ou descreva a ave e o AvesRAG sugere quais podem ser." })),
          el("div", { class: "botoes" },
            titulo && termoVisivel
              ? el("button", { class: "botao-contorno", type: "button", onclick: function () { location.hash = hashDoFiltro(null, null); } }, "Buscar em todas as aves")
              : termoVisivel ? el("button", { class: "botao-contorno", type: "button", onclick: limparBusca }, "Limpar a busca") : null,
            el("button", { class: "botao-contorno", type: "button", onclick: novaConversa }, "Identificar por descrição")))
      : null;
    var ordenacao = temFrequencia
      ? el("div", { class: "ordenar", role: "group", "aria-label": "Ordenar as aves" },
          ["nome", "vistas"].map(function (modo) {
            return el("button", { class: "chip-filtro", type: "button", "aria-pressed": (estado.ordenar || "nome") === modo ? "true" : "false",
              onclick: function () { estado.ordenar = modo; desenhar(); } },
              modo === "nome" ? "A a Z" : estado.onde ? "Mais vistas ali" : "Mais vistas na região");
          }))
      : null;
    return el("div", { class: "explorar" },
      blocoErro(),
      el("div", { class: "explorar-topo" },
        el("div", {}, el("h1", { texto: "Explorar aves" }),
          el("p", { class: "sub", texto: "Busque pelo nome ou filtre pelo grupo e escolha uma espécie para ver a ficha. São as " + todas.length + " aves de " + (estado.escopo ? estado.escopo.regiao : "Triângulo Mineiro (MG)") + " que o AvesRAG conhece." })),
        el("div", { class: "campo" }, el("label", { for: "busca", texto: "Buscar espécie" }), campo),
        estado.papel === "curadoria"
          ? el("button", { class: "botao-contorno", type: "button", onclick: function () { location.hash = "revisao"; } }, "Fila de revisão das fichas")
          : null),
      el("div", { class: "explorar-corpo" },
        lateral,
        el("div", { class: "explorar-lista", id: "explorar-lista" },
          el("div", { class: "lista-topo" },
            el("div", { class: "titulo-lista" },
              estado.ordem && estado.familia ? el("span", { class: "caminho", texto: doCatalogo("ordem", estado.ordem, "ordem_popular") }) : null,
              el("h2", { texto: titulo || (estado.busca.trim() ? "Resultado para “" + estado.busca.trim() + "”" : "Todas as espécies") })),
            el("div", { class: "lista-acoes" },
              ordenacao,
              el("span", { class: "restantes", texto: (lista.length === 1 ? "1 espécie" : lista.length + " espécies") + (titulo && estado.busca.trim() ? " com “" + estado.busca.trim() + "”" : "") }),
              estado.ordem || estado.busca || estado.onde ? el("button", { class: "link-botao", type: "button", onclick: function () { estado.busca = ""; if (estado.ordem || estado.onde) location.hash = "explorar"; else desenhar(); } }, "Limpar filtros") : null)),
          estado.onde && !estado.onde.no_escopo
            ? el("p", { class: "aviso-onde", role: "note", texto: "O AvesRAG conhece as " + todas.length + " aves de " + (estado.escopo ? estado.escopo.regiao : "Triângulo Mineiro (MG)") + ". Aqui aparecem as que também têm listas do eBird em " + rotuloOnde(estado.onde) + "; outras aves de lá ainda não estão na base." })
            : null,
          vazio,
          el("div", { class: "grade" }, cartoes))),
      estado.catalogo ? null : el("p", { class: "restantes", texto: "Carregando as espécies..." })
    );
  }

  // -- fila de revisão das fichas (só convite de curadoria) -----------------------

  function telaFila() {
    var fila = estado.fila || [];
    var cartoes = fila.map(function (e) {
      var cartao = el("button", { class: "cartao-especie", type: "button", onclick: function () { abrirDetalhe(e.species_id, "fila"); } },
        el("span", { class: "dados" },
          el("span", { class: "nome-comum", texto: e.nome }),
          el("span", { class: "cient", texto: e.nome_cientifico || "" }),
          el("span", { class: "familia", texto: e.texto_chars ? "Texto do WikiAves anexado (" + e.texto_chars + " caracteres)" : "Sem texto do WikiAves" }),
          e.motivos.map(function (m) {
            return el("span", { class: "familia", texto: m.campo + ": " + m.detalhe });
          })));
      return el("div", { class: "item-fila" }, cartao,
        el("button", { class: "botao-contorno botao-mini", type: "button", onclick: function () { concluirRevisao(e.species_id, e.nome, false); } }, "Marcar como revisada"));
    });
    var avisoFila = estado.avisoFila
      ? el("div", { class: "confirmada", role: "status" }, estado.avisoFila.nome + " saiu da fila. ",
          el("button", { class: "link-botao", type: "button", onclick: desfazerRevisao }, "Desfazer"))
      : null;
    return el("div", { class: "explorar" },
      blocoErro(),
      avisoFila,
      el("div", { class: "explorar-topo" },
        el("div", {}, el("h1", { texto: "Fila de revisão das fichas" }),
          el("p", { class: "sub", texto: "Fichas pendentes da revisão manual: primeiro as sem cor (fora da busca), depois as de uma cor só. Abra uma, corrija os campos e clique em Marcar como revisada para ela sair da fila." }))),
      el("div", { class: "explorar-lista" },
        el("div", { class: "lista-topo" },
          el("h2", { texto: "Pendentes" }),
          el("span", { class: "restantes", texto: fila.length === 1 ? "1 espécie" : fila.length + " espécies" })),
        el("div", { class: "grade" }, cartoes)),
      estado.fila ? null : el("p", { class: "restantes", texto: "Carregando a fila..." }));
  }

  // -- desenho ------------------------------------------------------------------

  // NA3: o retrato mora em retrato.js; o nó é o mesmo entre os desenhos (o retrato fica montado)
  function telaRetrato() {
    if (estado.retratoLigado === null) return el("div", {}, el("p", { class: "nota", texto: "Carregando o retrato…" }));
    if (!window.AvesRetrato || !estado.retratoLigado) {
      return el("div", {}, el("p", { class: "nota", texto: "O retrato não está disponível agora." }));
    }
    return window.AvesRetrato.tela({
      api: api,
      el: el,
      icone: icone,
      aviso: aviso,
      nomeProprio: nomeProprio,
      irParaInicio: novaConversa,
      abrirEspecie: function (id) { abrirDetalhe(id, "retrato"); },
      irParaTexto: function () { location.hash = "descrever"; },
      redesenhar: function () { if (estado.tela === "retrato") desenhar(); },
      // A3.1: o mesmo bloco do lugar; o retrato manda o lugar à própria sessão
      lugar: function () { return blocoLugar(true); },
      lugarLigado: lugarLigado,
      resumoLugar: resumoLugar,
      mandarLugar: mandarLugar,
      ouvirLugar: function (f) { if (ouvintesLugar.indexOf(f) < 0) ouvintesLugar.push(f); },
    });
  }

  function marcarNavegacao() {
    var explorando = estado.tela === "explorar" || (estado.tela === "detalhe" && estado.origem === "explorar");
    document.getElementById("nav-identificar").setAttribute("aria-current", explorando ? "false" : "page");
    document.getElementById("nav-explorar").setAttribute("aria-current", explorando ? "page" : "false");
  }

  function desenhar() {
    var ativo = document.activeElement;
    var id = ativo && ativo.id;
    var pos = ativo && ativo.selectionStart;
    var conteudo =
      estado.tela === "detalhe" && estado.detalhe ? telaDetalhe()
      : estado.tela === "fila" ? telaFila()
      : estado.tela === "explorar" ? telaExplorar()
      : estado.tela === "conversa" ? telaConversa()
      : estado.tela === "retrato" ? telaRetrato()
      : telaInicio();
    raiz.replaceChildren(conteudo);
    marcarNavegacao();
    document.body.classList.toggle("com-chat-aberto", estado.tela === "detalhe" && estado.chatAberto);
    document.body.classList.toggle("tela-retrato", estado.tela === "retrato"); // mais largo (retrato.css)
    document.body.classList.toggle("tela-explorar", estado.tela === "explorar"); // mais largo (tokens.css)
    if (estado.focoChat) {
      id = estado.focoChat; pos = null; estado.focoChat = null;
    }
    if (id) {
      var voltar = document.getElementById(id);
      if (voltar && voltar.focus) {
        voltar.focus();
        if (pos !== null && pos !== undefined && voltar.setSelectionRange) {
          try { voltar.setSelectionRange(pos, pos); } catch (e) {}
        }
      }
    }
  }

  document.getElementById("marca").addEventListener("click", function (ev) {
    ev.preventDefault();
    novaConversa();
  });
  document.getElementById("nav-identificar").addEventListener("click", function (ev) {
    ev.preventDefault();
    if (location.hash) location.hash = "";
    else { estado.tela = telaDaConversa(); desenhar(); }
  });
  document.getElementById("nav-explorar").addEventListener("click", function (ev) {
    ev.preventDefault();
    location.hash = "explorar";
  });
  window.addEventListener("hashchange", aplicarHash);

  // (a fila de revisão abre em #revisao, só com o papel de curadoria)
  // o papel do convite decide se a ficha mostra a curadoria (o servidor confere de novo)
  // só troca o texto do aviso: redesenhar a tela apagaria o que a pessoa já começou a digitar
  api("GET", "/api/escopo").then(function (e) {
    estado.escopo = e;
    Array.prototype.forEach.call(document.querySelectorAll(".texto-escopo"), function (n) { n.textContent = textoDoEscopo(); });
    Array.prototype.forEach.call(document.querySelectorAll(".link-explorar"), function (n) { n.textContent = textoExplorar(); });
    redesenharLugar();
    if (window.AvesRetrato && window.AvesRetrato.lugarMudou) window.AvesRetrato.lugarMudou();
  }).catch(function () {});
  // até 3 tentativas (1 s e 3 s depois); só sem resposta nenhuma a inicial fica só com o texto
  (function perguntarRetrato(tentativa) {
    api("GET", "/api/retrato/ligado").then(function (r) {
      estado.retratoLigado = !!r.ligado;
      estado.acerto = r.acerto || null;
      if (estado.tela === "inicio" || estado.tela === "retrato") desenhar();
    }).catch(function () {
      if (tentativa < 2) { setTimeout(function () { perguntarRetrato(tentativa + 1); }, tentativa ? 3000 : 1000); return; }
      estado.retratoLigado = false;
      if (estado.tela === "inicio" || estado.tela === "retrato") desenhar();
    });
  })(0);
  api("GET", "/api/eu").then(function (e) { estado.papel = e.papel; if (estado.tela === "detalhe" || estado.tela === "explorar") desenhar(); }).catch(function () {});

  // retoma a sessão ao recarregar a página (e abre a tela do hash, se houver)
  var id = lembrada();
  if (id) {
    api("GET", "/api/sessoes/" + encodeURIComponent(id))
      .then(function (v) { estado.visao = ajustarVisao(v); })
      .catch(function () { guardar(null); })
      .then(aplicarHash);
  } else {
    aplicarHash();
  }
})();
