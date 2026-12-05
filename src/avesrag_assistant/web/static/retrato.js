// Retrato da ave (planos/plano_retrato.md §3.3 e §3.4): a pessoa monta a ave tocando nas partes
// do desenho e nas opções, e as candidatas vêm da API a cada mudança (400 ms depois do último
// toque). JS puro, sem build. Todo texto vindo da API entra por textContent, nunca por innerHTML.
//
// - Os desenhos (retrato_modelos.js, gerado por prototipos/retrato/ferramentas/montar_modelos.py)
//   são as ilustrações do Bird Album de uma espécie por silhueta, com o relevo das penas e o mapa
//   das partes; a cor de cada parte é pintada por cima do relevo, num canvas.
// - Sem a caixa de texto, nenhuma chamada ao LLM: o retrato só tem valores do vocabulário. O texto
//   só vai quando a pessoa toca em "Usar o texto".
//
// app.js chama AvesRetrato.tela(ctx) para desenhar a tela; o nó é o mesmo entre as chamadas, para o
// retrato continuar montado quando a pessoa abre uma ficha e volta.
(function () {
  "use strict";

  var ESPERA = 400; // ms entre o último toque e a busca
  var CHAVE = "avesrag_retrato";
  var HEX = {
    preto: "#262626", branco: "#fafafa", cinza: "#9b9b9b", marrom: "#7a5230", bege: "#dcc69e",
    amarelo: "#f2cf2a", laranja: "#ee8a2a", vermelho: "#c8322b", verde: "#4f8a3c",
    azul: "#2f6db5", roxo: "#7b4ea3", rosa: "#e88fb0",
  };
  var NAO_VI = "#efe9dd";
  var DAS_PARTES = {
    cabeca: "da cabeça", olho: "dos olhos", garganta: "da garganta", peito: "do peito",
    barriga: "da barriga", dorso: "das costas", asas: "das asas", cauda: "da cauda",
    bico: "do bico", pernas: "das pernas",
  };
  var PEDIDOS = {
    silhueta: "com que ave ela parecia", tamanho: "o tamanho", marcas: "se havia alguma marca",
    cauda: "o formato da cauda", "bico:comprimento": "o comprimento do bico",
    "bico:espessura": "a espessura do bico", "bico:curvatura": "a curvatura do bico",
  };

  var ctx = null; // { api, el, nomeProprio, abrirEspecie, irParaTexto, redesenhar }
  var no = null; // o nó da tela, criado uma vez
  var folha = null; // a folha da paleta, no body
  var aviso = null;
  var O = null; // GET /api/retrato/config
  var ROTULO_PARTE = {};
  var carga = null; // Promise da configuração e dos desenhos
  var r = vazio();
  var textoEnviado = null; // o texto que vai junto ao retrato (só depois de "Usar o texto")
  var resposta = null; // a última resposta da API
  var sessao = lembrada();
  var mostrarTodas = false;
  var parteAberta = null;
  var focoAntes = null;
  var timer = null;
  var pedido = 0; // descarta respostas de buscas antigas
  var buscando = false;
  var erro = null;
  var confirmada = null; // { species_id, nome, voto }
  // as seções de opções se encolhem: uma aberta por vez, para a coluna caber na tela
  var SECOES = ["lugar", "tamanho", "silhueta", "marcas", "cauda", "bico", "texto"];
  var aberta = "tamanho";

  function vazio() {
    return { tamanho: null, silhueta: null, partes: {}, marcas: [], cauda: [], forma_cauda: null,
             bico: { comprimento: null, espessura: null, curvatura: null } };
  }

  function lembrada() {
    try { return sessionStorage.getItem(CHAVE); } catch (e) { return null; }
  }
  function guardar(id) {
    sessao = id;
    try {
      if (id) sessionStorage.setItem(CHAVE, id); else sessionStorage.removeItem(CHAVE);
    } catch (e) {}
  }

  function $(id) { return document.getElementById(id); }

  function itens() {
    var n = 0;
    if (r.tamanho) n++;
    if (r.silhueta) n++;
    n += Object.keys(r.partes).length;
    if (r.marcas.length) n++;
    if (r.cauda.length) n++;
    if (r.forma_cauda) n++;
    Object.keys(r.bico).forEach(function (d) { if (r.bico[d]) n++; });
    return n;
  }
  function visuais() { return r.silhueta ? itens() - 1 : itens(); }

  // o corpo do POST: só o que foi escolhido
  function corpo() {
    var c = {};
    if (r.tamanho) c.tamanho = r.tamanho;
    if (r.silhueta) c.silhueta = r.silhueta;
    if (Object.keys(r.partes).length) c.partes = r.partes;
    if (r.marcas.length) c.marcas = r.marcas;
    if (r.cauda.length) c.cauda = r.cauda;
    if (r.forma_cauda) c.forma_cauda = r.forma_cauda;
    var bico = {};
    Object.keys(r.bico).forEach(function (d) { if (r.bico[d]) bico[d] = r.bico[d]; });
    if (Object.keys(bico).length) c.bico = bico;
    if (textoEnviado) c.texto = textoEnviado;
    return c;
  }

  // ---------------------------------------------------------------------------
  // Desenhos: o relevo e o mapa das partes de cada modelo, pintados num canvas
  // ---------------------------------------------------------------------------

  var MOD = null;
  var IDX = {};
  var PIX = {}; // silhueta → {w, h, sombra, alfa, rot, cy, mascaras}
  var MINIS = {};
  var RGB = {};
  var BRANCO_BORDA = [251, 250, 246];

  function rgbDe(hex) {
    if (!RGB[hex]) RGB[hex] = [1, 3, 5].map(function (i) { return parseInt(hex.slice(i, i + 2), 16); });
    return RGB[hex];
  }

  function script(src) {
    return new Promise(function (ok, falha) {
      var s = document.createElement("script");
      s.src = src; s.onload = ok; s.onerror = falha;
      document.head.appendChild(s);
    });
  }

  function pixelsDe(url) {
    return new Promise(function (ok, falha) {
      var img = new Image();
      img.onload = function () {
        var c = document.createElement("canvas");
        c.width = img.naturalWidth; c.height = img.naturalHeight;
        var g = c.getContext("2d");
        g.drawImage(img, 0, 0);
        ok(g.getImageData(0, 0, c.width, c.height).data);
      };
      img.onerror = falha;
      img.src = url;
    });
  }

  function carregarModelos() {
    MOD = window.MODELOS;
    MOD.partes.forEach(function (p, i) { IDX[p] = i; });
    return Promise.all(Object.keys(MOD.modelos).map(function (sil) {
      var m = MOD.modelos[sil];
      return Promise.all([pixelsDe(m.sombra), pixelsDe(m.partes)]).then(function (px) {
        var n = m.w * m.h, sombra = new Uint8Array(n), alfa = new Uint8Array(n), rot = new Uint8Array(n);
        var soma = new Float64Array(MOD.partes.length), cont = new Float64Array(MOD.partes.length);
        for (var i = 0; i < n; i++) {
          sombra[i] = px[0][i * 4]; alfa[i] = px[0][i * 4 + 3]; rot[i] = px[1][i * 4];
          if (alfa[i] && rot[i] < MOD.partes.length) { soma[rot[i]] += Math.floor(i / m.w); cont[rot[i]]++; }
        }
        var cy = MOD.partes.map(function (_, k) { return cont[k] ? soma[k] / cont[k] : 0; });
        PIX[sil] = { w: m.w, h: m.h, sombra: sombra, alfa: alfa, rot: rot, cy: cy, mascaras: {} };
      });
    }));
  }

  // pinta o modelo: pintura = parte → [cores]; passo > 1 reduz (o retrato das candidatas)
  function compor(sil, pintura, passo) {
    var m = PIX[sil];
    var W = Math.ceil(m.w / passo), H = Math.ceil(m.h / passo), n = W * H;
    var cores = MOD.partes.map(function (p) {
      var cs = (pintura[p] || []).filter(function (c) { return HEX[c]; }).map(function (c) { return rgbDe(HEX[c]); });
      return cs.length ? cs : [rgbDe(NAO_VI)];
    });
    var col = new Float32Array(n * 3), corpo_ = new Uint8Array(n), fonte = new Int32Array(n);
    for (var y = 0; y < H; y++) {
      for (var x = 0; x < W; x++) {
        var j = y * W + x, i = (y * passo) * m.w + x * passo;
        fonte[j] = i;
        if (!m.alfa[i]) continue;
        var l = m.rot[i], c;
        if (l === MOD.borda) c = BRANCO_BORDA;
        else { var cs = cores[l]; c = cs.length > 1 && y * passo > m.cy[l] ? cs[1] : cs[0]; corpo_[j] = 1; }
        col[j * 3] = c[0]; col[j * 3 + 1] = c[1]; col[j * 3 + 2] = c[2];
      }
    }
    if (passo === 1) suavizar(col, corpo_, W, H, 2);
    var img = new ImageData(W, H), d = img.data;
    for (var k = 0; k < n; k++) {
      var a = m.alfa[fonte[k]];
      if (!a) continue;
      var s = m.sombra[fonte[k]] / 128;
      d[k * 4] = col[k * 3] * s; d[k * 4 + 1] = col[k * 3 + 1] * s; d[k * 4 + 2] = col[k * 3 + 2] * s;
      d[k * 4 + 3] = a;
    }
    var cv = document.createElement("canvas");
    cv.width = W; cv.height = H;
    cv.getContext("2d").putImageData(img, 0, 0);
    return cv;
  }

  // média numa janela (2r+1), só entre pixels do corpo: a troca de cor entre partes fica macia
  function suavizar(col, corpo_, W, H, raio) {
    var tmp = new Float32Array(col.length);
    [[1, 0], [0, 1]].forEach(function (dir, passada) {
      var de = passada ? tmp : col, para = passada ? col : tmp;
      for (var y = 0; y < H; y++) {
        for (var x = 0; x < W; x++) {
          var j = y * W + x;
          if (!corpo_[j]) { para[j * 3] = de[j * 3]; para[j * 3 + 1] = de[j * 3 + 1]; para[j * 3 + 2] = de[j * 3 + 2]; continue; }
          var r0 = 0, g0 = 0, b0 = 0, q = 0;
          for (var t = -raio; t <= raio; t++) {
            var xx = x + dir[0] * t, yy = y + dir[1] * t;
            if (xx < 0 || yy < 0 || xx >= W || yy >= H) continue;
            var v = yy * W + xx;
            if (!corpo_[v]) continue;
            r0 += de[v * 3]; g0 += de[v * 3 + 1]; b0 += de[v * 3 + 2]; q++;
          }
          para[j * 3] = r0 / q; para[j * 3 + 1] = g0 / q; para[j * 3 + 2] = b0 / q;
        }
      }
    });
  }

  // a máscara de uma parte, para o realce (a sugerida ou a que está sob o dedo)
  function mascara(sil, parte, cor) {
    var m = PIX[sil], chave = parte + cor.join();
    if (m.mascaras[chave]) return m.mascaras[chave];
    var img = new ImageData(m.w, m.h), d = img.data, k = IDX[parte];
    for (var i = 0; i < m.w * m.h; i++) {
      if (m.rot[i] !== k || !m.alfa[i]) continue;
      d[i * 4] = cor[0]; d[i * 4 + 1] = cor[1]; d[i * 4 + 2] = cor[2]; d[i * 4 + 3] = cor[3];
    }
    m.mascaras[chave] = img;
    return img;
  }

  function parteEm(sil, cv, e) {
    var m = PIX[sil], q = cv.getBoundingClientRect();
    var x = Math.floor((e.clientX - q.left) * m.w / q.width), y = Math.floor((e.clientY - q.top) * m.h / q.height);
    if (x < 0 || y < 0 || x >= m.w || y >= m.h) return null;
    var i = y * m.w + x, l = m.rot[i];
    return m.alfa[i] > 40 && l < MOD.partes.length ? MOD.partes[l] : null;
  }

  function silhuetaDe(s) { return s && MOD.modelos[s] ? s : "passarinho"; }

  function miniatura(mini) {
    var sil = silhuetaDe(mini.silhueta), chave = sil + JSON.stringify(mini.partes);
    if (!MINIS[chave]) MINIS[chave] = compor(sil, mini.partes, 4).toDataURL();
    return MINIS[chave];
  }

  // as cores concordando com a parte ("Cabeça: preta", "Asas: pretas"), pela tabela do retrato.yaml
  function coresNa(parte, cores) {
    var c = O.concordancia || { partes: {}, cores: {} };
    var forma = c.partes[parte] || "m";
    return cores.map(function (cor) { return (c.cores[cor] || {})[forma] || cor; }).join(" e ");
  }

  function descreverPintura() {
    var ditas = MOD.partes.filter(function (p) { return (r.partes[p] || []).length; })
      .map(function (p) { return ROTULO_PARTE[p] + " " + coresNa(p, r.partes[p]); });
    return ditas.length ? ditas.join(", ") : "nenhuma cor escolhida";
  }

  // ---------------------------------------------------------------------------
  // A busca
  // ---------------------------------------------------------------------------

  function agendar(ja) {
    clearTimeout(timer);
    confirmada = null;
    timer = setTimeout(buscar, ja ? 0 : ESPERA);
  }

  function abrirSessao() {
    if (sessao) return Promise.resolve(sessao);
    return ctx.api("POST", "/api/retratos").then(function (s) {
      guardar(s.id);
      // A3.1: o lugar já confirmado vai junto com a sessão nova
      return (ctx.mandarLugar ? ctx.mandarLugar("/api/retratos/" + encodeURIComponent(s.id)) : Promise.resolve())
        .then(function () { return s.id; });
    });
  }

  function buscar() {
    if (!itens() && !textoEnviado) { resposta = null; erro = null; atualizar(); return; }
    var meu = ++pedido;
    var comTexto = !!textoEnviado;
    buscando = true;
    atualizarCandidatas();
    var enviar = function (id) {
      return ctx.api("POST", "/api/retratos/" + encodeURIComponent(id) + "/candidatas", { retrato: corpo() });
    };
    abrirSessao()
      .then(function (id) {
        return enviar(id).catch(function (e) {
          if (e.status !== 404) throw e;
          guardar(null); // a sessão expirou: abre outra e tenta de novo
          return abrirSessao().then(enviar);
        });
      })
      .then(function (res) {
        if (meu !== pedido) return;
        resposta = res;
        erro = null;
      })
      .catch(function (e) {
        if (meu !== pedido) return;
        if (comTexto && [400, 429, 503].indexOf(e.status) >= 0) {
          textoEnviado = null; // o texto foi recusado: o retrato segue sem ele
          erro = e.message;
          agendar(true);
          return;
        }
        erro = e.message;
      })
      .then(function () {
        if (meu !== pedido) return;
        buscando = false;
        atualizar();
      });
  }

  function confirmar(c) {
    return ctx.api("POST", "/api/retratos/" + encodeURIComponent(sessao) + "/confirmar", { species_id: c.species_id })
      .then(function () {
        confirmada = { species_id: c.species_id, nome: ctx.nomeProprio(c.nome), nome_cientifico: c.nome_cientifico, voto: null };
        erro = null;
      })
      .catch(function (e) { erro = e.message; })
      .then(atualizar);
  }

  function naLista(speciesId) {
    return ((resposta && resposta.candidatas) || []).filter(function (c) { return c.species_id === speciesId; })[0] || null;
  }

  function votar(voto) {
    ctx.api("POST", "/api/retratos/" + encodeURIComponent(sessao) + "/voto", { voto: voto })
      .then(function () { confirmada.voto = voto; })
      .catch(function (e) { erro = e.message; })
      .then(atualizar);
  }

  function recomecar() {
    clearTimeout(timer);
    pedido++;
    r = vazio();
    textoEnviado = null;
    resposta = null;
    erro = null;
    confirmada = null;
    mostrarTodas = false;
    buscando = false;
    aberta = "tamanho";
    guardar(null); // outro retrato, outra sessão
    $("rt-texto").value = "";
    atualizar();
    window.scrollTo(0, 0);
  }

  // ---------------------------------------------------------------------------
  // A tela
  // ---------------------------------------------------------------------------

  function el() { return ctx.el.apply(null, arguments); }

  function chip(rotulo, ativo, aoClicar, extra) {
    extra = extra || {};
    return el("button", {
      type: "button", class: "chip-filtro rt-opcao", "aria-pressed": ativo ? "true" : "false",
      title: extra.titulo || null, "data-chave": extra.chave || null, onclick: aoClicar,
    }, extra.cor ? el("span", { class: "bolinha", style: "background:" + extra.cor }) : null, rotulo);
  }

  function alternar(lista, valor) {
    var i = lista.indexOf(valor);
    if (i >= 0) lista.splice(i, 1); else lista.push(valor);
  }

  function mudar(f) { return function () { f(); atualizar(); agendar(); }; }

  function trocar(caixa, filhos) { $(caixa).replaceChildren.apply($(caixa), filhos); }

  function montarOpcoes() {
    trocar("rt-tamanhos", O.tamanhos.map(function (t) {
      return chip(t.rotulo, r.tamanho === t.id, mudar(function () { r.tamanho = r.tamanho === t.id ? null : t.id; }));
    }));
    trocar("rt-silhuetas", O.silhuetas.map(function (s) {
      return chip(s.rotulo, r.silhueta === s.id, mudar(function () { r.silhueta = r.silhueta === s.id ? null : s.id; }));
    }));
    trocar("rt-partes", O.partes.map(function (p) {
      var cores = r.partes[p.id] || [];
      return chip(p.rotulo + (cores.length ? ": " + coresNa(p.id, cores) : ""), cores.length > 0,
        function () { abrirFolha(p.id); },
        { cor: cores.length ? HEX[cores[0]] : NAO_VI, chave: "parte:" + p.id });
    }));
    trocar("rt-marcas", O.grupos_marcas.map(function (g) {
      // o nome do grupo na mesma linha dos botões: a seção fica mais baixa
      return el("div", { class: "opcoes grupo", role: "group", "aria-label": g.rotulo },
        el("span", { class: "rotulo-grupo", texto: g.rotulo }),
        O.marcas.filter(function (m) { return m.grupo === g.id; }).map(function (m) {
          return chip(m.rotulo, r.marcas.indexOf(m.id) >= 0, mudar(function () { alternar(r.marcas, m.id); }), { titulo: m.descricao });
        }));
    }));
    trocar("rt-cauda-comprimento", O.forma_cauda.map(function (v) {
      return chip(v.rotulo, r.forma_cauda === v.id, mudar(function () { r.forma_cauda = r.forma_cauda === v.id ? null : v.id; }));
    }));
    trocar("rt-cauda-formato", O.caudas.map(function (v) {
      return chip(v.rotulo, r.cauda.indexOf(v.id) >= 0, mudar(function () { r.cauda = r.cauda.indexOf(v.id) >= 0 ? [] : [v.id]; }));
    }));
    trocar("rt-bico", O.bico.map(function (b) {
      return el("div", {}, el("p", { class: "rotulo-linha", texto: b.rotulo }),
        el("div", { class: "opcoes", "data-chave": "bico:" + b.dimensao }, b.valores.map(function (v) {
          return chip(v.rotulo, r.bico[b.dimensao] === v.id, mudar(function () {
            r.bico[b.dimensao] = r.bico[b.dimensao] === v.id ? null : v.id;
          }));
        })));
    }));
  }

  function montarBoneco(sugerida) {
    var caixa = $("rt-boneco");
    var sil = silhuetaDe(r.silhueta);
    var m = PIX[sil], info = MOD.modelos[sil];
    var parte = sugerida && sugerida.indexOf("parte:") === 0 ? sugerida.slice(6) : null;
    var tela = el("div", { class: "tela-boneco" });
    tela.style.aspectRatio = m.w + " / " + m.h;
    // até 560 px, e baixo o bastante para a coluna fixa (com a dica e as partes) caber na tela
    var largura = Math.round(m.w >= m.h ? 560 : 540 * m.w / m.h);
    tela.style.maxWidth = "min(" + largura + "px, calc((100vh - 480px) * " + (m.w / m.h).toFixed(3) + "))";
    var pintura = compor(sil, r.partes, 1);
    pintura.className = "pintura";
    pintura.setAttribute("role", "img");
    pintura.setAttribute("aria-label", "Retrato (" + info.especie + " como modelo): " + descreverPintura());
    var realce = document.createElement("canvas"), toque = document.createElement("canvas");
    [realce, toque].forEach(function (c) { c.width = m.w; c.height = m.h; c.setAttribute("aria-hidden", "true"); });
    realce.className = "realce sugerida-parte"; toque.className = "realce";
    if (parte && IDX[parte] !== undefined) realce.getContext("2d").putImageData(mascara(sil, parte, [232, 185, 49, 120]), 0, 0);
    tela.appendChild(pintura); tela.appendChild(realce); tela.appendChild(toque);
    var sob = null;
    tela.addEventListener("pointermove", function (e) {
      var p = parteEm(sil, pintura, e);
      if (p === sob) return;
      sob = p;
      var g = toque.getContext("2d");
      g.clearRect(0, 0, m.w, m.h);
      if (p) g.putImageData(mascara(sil, p, [53, 108, 153, 70]), 0, 0);
      tela.style.cursor = p ? "pointer" : "default";
      tela.title = p ? ROTULO_PARTE[p] : "";
    });
    tela.addEventListener("pointerleave", function () { sob = null; toque.getContext("2d").clearRect(0, 0, m.w, m.h); });
    tela.addEventListener("click", function (e) {
      var p = parteEm(sil, pintura, e);
      if (p) abrirFolha(p);
    });
    caixa.replaceChildren(tela);
    // só o modelo; o crédito do Bird Album (CC BY 4.0) fica na página de créditos
    $("rt-credito").textContent = "Modelo: " + info.especie;
  }

  function textoSugerida(chave) {
    if (!chave) return ["Toque numa parte do desenho para escolher a cor."];
    var pedido_ = chave.indexOf("parte:") === 0 ? "a cor " + (DAS_PARTES[chave.slice(6)] || chave.slice(6)) : PEDIDOS[chave] || chave;
    return ["Agora ajuda saber: ", el("strong", { texto: pedido_ }), "."];
  }

  function marcarSugerida(chave) {
    Array.prototype.forEach.call(no.querySelectorAll(".sugerida"), function (n) { n.classList.remove("sugerida"); });
    if (!chave) return;
    var alvo = null;
    var sec = chave.indexOf("bico:") === 0 ? "bico" : chave;
    if (SECOES.indexOf(sec) >= 0 && $("rt-cab-" + sec)) $("rt-cab-" + sec).classList.add("sugerida");
    if (chave === "tamanho") alvo = $("rt-tamanhos");
    else if (chave === "silhueta") alvo = $("rt-silhuetas");
    else if (chave === "cauda") alvo = $("rt-cauda-formato");
    else if (chave.indexOf("bico:") === 0) alvo = no.querySelector('#rt-bico [data-chave="' + chave + '"]');
    else if (chave.indexOf("parte:") === 0) alvo = no.querySelector('#rt-partes [data-chave="' + chave + '"]');
    if (alvo) alvo.classList.add("sugerida");
  }

  function cartao(c, i) {
    c = Object.assign({}, c, { nome: ctx.nomeProprio(c.nome) });
    var compacta = i >= apresentadas(); // as do "Ver mais" vêm sem foto, para a lista não crescer demais
    var figuras = compacta ? null : el("div", { class: "figuras" },
      c.foto ? el("img", { src: c.foto.url, alt: "Foto de " + c.nome, loading: "lazy" }) : null,
      c.mini && PIX.passarinho ? el("img", { class: "mini", src: miniatura(c.mini), alt: "Retrato de " + c.nome + " pela ficha", title: "Retrato pela ficha" }) : null);
    // as palavras da conversa ("Combina: …"), curtas para a coluna estreita; a cor só reforça
    var por = el("div", { class: "por" },
      c.bate.length ? el("p", { class: "bate" }, el("b", { texto: "Combina: " }), c.bate.slice(0, 4).join(", ")) : null,
      c.conflita.length ? el("p", { class: "conflita" }, el("b", { texto: "Não combina: " }), c.conflita.slice(0, 3).join(", ")) : null);
    var escolhida = confirmada && confirmada.species_id === c.species_id;
    return el("div", { class: "cand" + (compacta ? " compacta" : "") + (escolhida ? " escolhida" : "") },
      figuras,
      el("div", {},
        el("h3", { texto: (i + 1) + ". " + c.nome }),
        el("p", { class: "cient", texto: c.nome_cientifico }),
        compacta ? null : por,
        !compacta && c.foto ? el("p", { class: "credito", texto: c.foto.credito }) : null,
        el("div", { class: "acoes-cand" },
          el("button", { type: "button", class: "botao botao-compacto", disabled: !!confirmada, onclick: function () { confirmar(c); } }, escolhida ? "Confirmada" : "É essa"),
          el("button", { type: "button", class: "botao-contorno botao-compacto", onclick: function () { ctx.abrirEspecie(c.species_id); } }, "Ver detalhes"))));
  }

  function blocoConfirmada() {
    if (!confirmada) return null;
    var id = confirmada.species_id;
    var voto = confirmada.voto
      ? el("div", { class: "feedback" }, el("span", { texto: confirmada.voto === "ajudou"
          ? "Obrigado. Sua resposta entra na avaliação do AvesRAG." : "Obrigado. Vamos usar isso para melhorar a busca." }))
      : el("div", { class: "feedback" },
          el("span", { texto: "A identificação ajudou? Sua resposta melhora a base." }),
          el("div", { class: "botoes" },
            el("button", { class: "botao-contorno botao-compacto", type: "button", onclick: function () { votar("ajudou"); } }, "Ajudou"),
            el("button", { class: "botao-contorno botao-compacto", type: "button", onclick: function () { votar("nao_ajudou"); } }, "Não ajudou")));
    return el("div", { class: "rt-fim" },
      el("div", { class: "confirmada", role: "status" }, ctx.icone(["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "m8 12 3 3 5-6"], 22),
        el("span", { texto: "Identificação confirmada: " + confirmada.nome + " (" + confirmada.nome_cientifico + ")." })),
      el("div", { class: "botoes" },
        el("button", { class: "botao botao-compacto", type: "button", onclick: function () { ctx.abrirEspecie(id); } }, "Ver a ficha da espécie"),
        el("button", { class: "botao-contorno botao-compacto", type: "button", onclick: function () { recomecar(); ctx.irParaInicio(); } }, "Identificar outra ave")),
      voto);
  }

  // quantas a tela mostra antes do "Ver mais" (config/retrato.yaml, 5 como na conversa)
  function apresentadas() { return (O && O.apresentadas) || 5; }

  function atualizarCandidatas() {
    if (!no || !no.isConnected) return; // a pessoa está numa ficha: desenha ao voltar
    var caixa = $("rt-candidatas");
    var mais = $("rt-ver-mais");
    var resumo = $("rt-resumo");
    var lista = (resposta && resposta.candidatas) || [];
    var minimo = O.minimo_visuais;
    var filhos = [];
    if (erro) {
      filhos.push(el("div", { class: "erro", role: "alert" }, el("span", { texto: erro }),
        el("div", { class: "acoes" }, el("button", { class: "botao botao-compacto", type: "button",
          onclick: function () { erro = null; agendar(true); } }, "Tentar de novo"))));
    }
    filhos.push(blocoConfirmada());
    if (visuais() < minimo) {
      filhos.push(el("p", { class: "rt-vazio", texto: "Escolha pelo menos " + minimo + " itens (tamanho, cores, marcas, cauda ou bico) para ver as candidatas." }));
      lista = [];
    } else if (!lista.length) {
      filhos.push(el("p", { class: "rt-vazio", texto: buscando ? "Procurando a sua ave…" : "Nenhuma candidata ainda." }));
    } else {
      lista.slice(0, mostrarTodas ? lista.length : apresentadas()).forEach(function (c, i) { filhos.push(cartao(c, i)); });
    }
    caixa.replaceChildren.apply(caixa, filhos.filter(Boolean));
    caixa.setAttribute("aria-busy", buscando ? "true" : "false");
    caixa.classList.toggle("rt-buscando", buscando && lista.length > 0); // as de antes, apagadas, até chegar a resposta
    $("rt-girando").hidden = !buscando;
    mais.hidden = lista.length <= apresentadas();
    mais.textContent = mostrarTodas ? "Ver menos" : "Ver mais";
    resumo.hidden = !lista.length;
    resumo.textContent = "Pode ser: " + lista.slice(0, 3).map(function (c) { return c.nome; }).join(", ");
  }

  function atualizar() {
    if (!no || !O || !MOD || !no.isConnected) return;
    var sugerida = resposta && itens() ? resposta.sugerida : null;
    montarOpcoes();
    resumos();
    abrirSecao(aberta);
    montarBoneco(sugerida);
    marcarSugerida(sugerida);
    $("rt-dica").replaceChildren.apply($("rt-dica"), textoSugerida(sugerida));
    var n = itens();
    $("rt-contador").textContent = n === 1 ? "1 item" : n + " itens";
    $("rt-usar-texto").hidden = false;
    $("rt-tirar-texto").hidden = !textoEnviado;
    $("rt-texto-nota").textContent = textoEnviado
      ? "O texto está ajudando a busca. Mudou? Toque em \"Usar o texto\" de novo."
      : "Opcional. O texto só vai quando você tocar em \"Usar o texto\".";
    atualizarCandidatas();
  }

  // ---------------------------------------------------------------------------
  // A folha da paleta
  // ---------------------------------------------------------------------------

  function abrirFolha(parte) {
    parteAberta = parte;
    focoAntes = document.activeElement;
    $("rt-folha-titulo").textContent = "A cor " + (DAS_PARTES[parte] || ROTULO_PARTE[parte]);
    montarPaleta();
    folha.hidden = false;
    var primeiro = $("rt-paleta").querySelector("button");
    if (primeiro) primeiro.focus();
  }

  function fecharFolha() {
    if (folha.hidden) return;
    folha.hidden = true;
    parteAberta = null;
    atualizar();
    agendar();
    if (focoAntes && document.body.contains(focoAntes)) focoAntes.focus();
  }

  function montarPaleta() {
    var caixa = $("rt-paleta");
    var atuais = r.partes[parteAberta] || [];
    caixa.replaceChildren.apply(caixa, O.cores.map(function (cor, i) {
      return el("button", {
        type: "button", class: "cor", "aria-pressed": atuais.indexOf(cor) >= 0 ? "true" : "false",
        onclick: function () {
          var lista = (r.partes[parteAberta] || []).slice();
          if (lista.indexOf(cor) >= 0) lista.splice(lista.indexOf(cor), 1);
          else { if (lista.length >= O.maximo_cores) lista.shift(); lista.push(cor); }
          if (lista.length) r.partes[parteAberta] = lista; else delete r.partes[parteAberta];
          montarPaleta();
          caixa.querySelectorAll("button")[i].focus();
        },
      }, el("span", { class: "amostra", style: "background:" + (HEX[cor] || NAO_VI) }), cor);
    }));
  }

  function criarFolha() {
    folha = el("div", { class: "rt-folha", role: "dialog", "aria-modal": "true", "aria-labelledby": "rt-folha-titulo", hidden: true },
      el("div", { class: "folha-caixa" },
        el("h3", { id: "rt-folha-titulo", texto: "Cor" }),
        el("p", { class: "nota", texto: "Até " + O.maximo_cores + " cores. Na dúvida, deixe \"não vi\"." }),
        el("div", { class: "paleta", id: "rt-paleta" }),
        el("div", { class: "folha-acoes" },
          el("button", { type: "button", class: "botao-contorno botao-compacto", onclick: function () { delete r.partes[parteAberta]; fecharFolha(); } }, "Não vi"),
          el("button", { type: "button", class: "botao botao-compacto", onclick: fecharFolha }, "Pronto"))));
    folha.addEventListener("click", function (e) { if (e.target === folha) fecharFolha(); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && folha && !folha.hidden) fecharFolha(); });
    document.body.appendChild(folha);
  }

  // ---------------------------------------------------------------------------
  // Montagem
  // ---------------------------------------------------------------------------

  // Uma seção que encolhe: o cabeçalho é um botão com o título e o resumo do que foi marcado.
  function secao(id, titulo, corpo) {
    return el("div", { class: "bloco secao", id: "rt-secao-" + id },
      el("button", { type: "button", class: "cab-secao", id: "rt-cab-" + id, "aria-expanded": "false",
                     "aria-controls": "rt-corpo-" + id, onclick: function () { abrirSecao(aberta === id ? null : id); } },
        el("span", { class: "titulo-secao", texto: titulo }),
        el("span", { class: "resumo-secao", id: "rt-resumo-" + id }),
        el("span", { class: "seta-secao", "aria-hidden": "true" })),
      el("div", { class: "corpo-secao", id: "rt-corpo-" + id }, corpo));
  }

  function abrirSecao(id) {
    aberta = id;
    SECOES.forEach(function (s) {
      var corpo = $("rt-corpo-" + s), cab = $("rt-cab-" + s);
      if (!corpo) return;
      corpo.hidden = s !== aberta;
      cab.setAttribute("aria-expanded", s === aberta ? "true" : "false");
      $("rt-secao-" + s).classList.toggle("aberta", s === aberta);
    });
  }

  function rotuloDe(lista, id) {
    var x = lista.filter(function (v) { return v.id === id; })[0];
    return x ? x.rotulo : id;
  }

  // o que já foi marcado em cada seção, para ler com ela fechada
  function resumos() {
    var bico = O.bico.filter(function (b) { return r.bico[b.dimensao]; })
      .map(function (b) { return rotuloDe(b.valores, r.bico[b.dimensao]); });
    var cauda = (r.forma_cauda ? [rotuloDe(O.forma_cauda, r.forma_cauda)] : [])
      .concat(r.cauda.map(function (c) { return rotuloDe(O.caudas, c); }));
    var textos = {
      tamanho: r.tamanho ? rotuloDe(O.tamanhos, r.tamanho) : "",
      silhueta: r.silhueta ? rotuloDe(O.silhuetas, r.silhueta) : "",
      marcas: r.marcas.map(function (m) { return rotuloDe(O.marcas, m); }).join(", "),
      cauda: cauda.join(", "),
      bico: bico.join(", "),
      texto: textoEnviado ? "em uso" : "",
      lugar: ctx.resumoLugar ? ctx.resumoLugar() : "",
    };
    SECOES.forEach(function (s) {
      var n = $("rt-resumo-" + s);
      if (n) n.textContent = textos[s] || "não marcado";
      if (n) n.classList.toggle("vazio-secao", !textos[s]);
    });
  }

  function criarTela() {
    var texto = el("textarea", { id: "rt-texto", rows: "2", maxlength: String(O.caracteres_texto),
                                 placeholder: "Cantava no fio, andava em bando…" });
    var usar = function () {
      var t = texto.value.trim();
      textoEnviado = t || null;
      atualizar();
      agendar(true);
    };
    no = el("div", { class: "retrato" },
      ctx.aviso(),
      el("div", { class: "topo" },
        el("div", {}, el("h1", { texto: "Monte o retrato da ave" }),
          el("p", { class: "sub", texto: "Toque no que você lembra. O que não viu, deixe como está." })),
        el("div", { class: "topo-acoes" },
          el("span", { class: "rt-contador", id: "rt-contador", "aria-live": "polite" }),
          el("button", { type: "button", class: "botao-contorno botao-compacto", onclick: recomecar }, "Recomeçar"),
          el("a", { class: "botao-contorno botao-compacto", href: "#descrever", onclick: function (ev) { ev.preventDefault(); ctx.irParaTexto(); } }, "Prefiro descrever em texto"))),
      el("div", { class: "layout" },
        // 1ª coluna: as opções; 2ª: o desenho com as cores (fixo na tela ao rolar); 3ª: as candidatas
        el("section", { class: "coluna-opcoes", "aria-label": "Opções do retrato" },
          // A3.1 (plano_ciclo4.md): o lugar primeiro; o bloco é o do app.js, o mesmo da entrada por texto
          secao("lugar", "Onde você viu?", ctx.lugar ? ctx.lugar() : null),
          secao("tamanho", "Tamanho", el("div", { class: "opcoes", id: "rt-tamanhos", role: "group", "aria-label": "Tamanho" })),
          secao("silhueta", "Parecia com…", el("div", { class: "opcoes silhuetas", id: "rt-silhuetas", role: "group", "aria-label": "Silhueta" })),
          secao("marcas", "Alguma marca?", el("div", { id: "rt-marcas" })),
          secao("cauda", "A cauda", [
            el("p", { class: "rotulo-linha", texto: "Comprimento" }),
            el("div", { class: "opcoes", id: "rt-cauda-comprimento", role: "group", "aria-label": "Comprimento da cauda" }),
            el("p", { class: "rotulo-linha", texto: "Formato" }),
            el("div", { class: "opcoes", id: "rt-cauda-formato", role: "group", "aria-label": "Formato da cauda" })]),
          secao("bico", "O bico", el("div", { id: "rt-bico" })),
          secao("texto", "Algo mais?", [
            el("label", { class: "rotulo-linha", for: "rt-texto", texto: "O que mais chamou atenção: o som, o que ela fazia (opcional)" }),
            texto,
            el("div", { class: "opcoes linha-texto" },
              el("button", { type: "button", class: "botao-contorno botao-compacto", id: "rt-usar-texto", onclick: usar }, "Usar o texto"),
              el("button", { type: "button", class: "botao-contorno botao-compacto", id: "rt-tirar-texto", hidden: true,
                             onclick: function () { texto.value = ""; usar(); } }, "Tirar o texto")),
            el("p", { class: "nota", id: "rt-texto-nota" })])),
        el("section", { class: "coluna-imagem", "aria-label": "As cores da ave" },
          el("div", { class: "bloco" },
            el("h2", { texto: "As cores" }),
            el("p", { class: "dica", id: "rt-dica", "aria-live": "polite" }),
            el("div", { class: "boneco", id: "rt-boneco" }),
            el("p", { class: "credito-silhueta", id: "rt-credito" }),
            el("div", { class: "opcoes partes", id: "rt-partes", role: "group", "aria-label": "Partes do corpo" }))),
        el("aside", { class: "coluna-candidatas", id: "rt-painel", "aria-label": "Candidatas" },
          el("div", { class: "rt-cab-painel" }, el("h2", { texto: "Pode ser…" }),
            el("span", { class: "girar", id: "rt-girando", hidden: true, "aria-hidden": "true" })),
          el("div", { id: "rt-candidatas", "aria-live": "polite" }),
          el("button", { type: "button", class: "botao-contorno botao-compacto", id: "rt-ver-mais", hidden: true,
                         onclick: function () { mostrarTodas = !mostrarTodas; atualizarCandidatas(); } }, "Ver mais"))),
      el("a", { class: "resumo-movel", id: "rt-resumo", href: "#retrato", hidden: true,
                onclick: function (ev) { ev.preventDefault(); $("rt-painel").scrollIntoView({ block: "start" }); } }));
    criarFolha();
    vigiarBarra();
  }

  // No celular, a barra fixa "Pode ser: …" cobria os botões das partes logo abaixo do desenho.
  // Ela some enquanto as partes ou as próprias candidatas estão na tela (ali ela não ajuda) e volta
  // quando a pessoa rola até as opções.
  function vigiarBarra() {
    if (!window.IntersectionObserver) return;
    // as partes: qualquer pedaço à vista já seria coberto; o painel: só conta quando um quarto dele
    // está na tela (a borda de cima aparecendo não mostra nenhuma candidata ainda)
    var vistos = {};
    var marcar = function (minimo) {
      return function (entradas) {
        entradas.forEach(function (e) { vistos[e.target.id] = e.isIntersecting && e.intersectionRatio >= minimo; });
        no.classList.toggle("barra-recolhida", !!(vistos["rt-partes"] || vistos["rt-painel"]));
      };
    };
    var partes = no.querySelector("#rt-partes"), painel = no.querySelector("#rt-painel");
    if (partes) new IntersectionObserver(marcar(0), { threshold: [0] }).observe(partes);
    if (painel) new IntersectionObserver(marcar(0.25), { threshold: [0, 0.25] }).observe(painel);
  }

  // A3.1: o lugar mudou (no bloco ou porque a API passou a oferecê-lo): o resumo da seção, a
  // seção à vista ou não e, com a sessão aberta, o lugar na sessão
  function lugarMudou() {
    if (!no) return;
    var s = no.querySelector("#rt-secao-lugar"); // a tela pode ainda não estar no documento
    if (s) s.hidden = !(ctx.lugarLigado && ctx.lugarLigado());
    resumos();
    if (sessao && ctx.mandarLugar) ctx.mandarLugar("/api/retratos/" + encodeURIComponent(sessao));
  }

  function carregar() {
    if (carga) return carga;
    carga = Promise.all([
      ctx.api("GET", "/api/retrato/config"),
      script("/static/retrato_modelos.js").then(carregarModelos),
    ]).then(function (res) {
      O = res[0];
      O.partes.forEach(function (p) { ROTULO_PARTE[p.id] = p.rotulo; });
      criarTela();
      if (ctx.ouvirLugar) ctx.ouvirLugar(lugarMudou);
      lugarMudou();
    });
    carga.catch(function () { carga = null; }); // tenta de novo na próxima vez
    return carga;
  }

  window.AvesRetrato = {
    lugarMudou: lugarMudou,
    // para a ferramenta que gera os quadros da animação do início (scripts/gerar_animacao_retrato.py):
    // o desenho pintado pela mesma regra da tela, uma imagem por pintura, e o centro de cada parte
    // (em fração da largura e da altura), para o "dedo" da animação tocar no lugar certo
    pintar: function (sil, pinturas, largura) {
      return script("/static/retrato_modelos.js").then(carregarModelos).then(function () {
        var m = PIX[sil], centros = {};
        MOD.partes.forEach(function (p, k) {
          var sx = 0, sy = 0, q = 0;
          for (var i = 0; i < m.w * m.h; i++) {
            if (m.rot[i] === k && m.alfa[i] > 40) { sx += i % m.w; sy += Math.floor(i / m.w); q++; }
          }
          if (q) centros[p] = [sx / q / m.w, sy / q / m.h];
        });
        var quadros = pinturas.map(function (pintura) {
          var cv = compor(sil, pintura, 1), saida = document.createElement("canvas");
          saida.width = largura; saida.height = Math.round(m.h * largura / m.w);
          var g = saida.getContext("2d");
          g.imageSmoothingQuality = "high";
          g.drawImage(cv, 0, 0, saida.width, saida.height);
          return saida.toDataURL("image/webp", 0.9);
        });
        return { quadros: quadros, centros: centros, w: m.w, h: m.h };
      });
    },
    // ctx:{ api, el, icone, aviso, nomeProprio, abrirEspecie(species_id), irParaTexto(), irParaInicio(),
    //        redesenhar() }
    // a ficha aberta pelo retrato pergunta se a ave está entre as candidatas e confirma por aqui
    naLista: function (speciesId) { return !confirmada && !!naLista(speciesId); },
    confirmar: function (speciesId) {
      var c = naLista(speciesId);
      return c ? confirmar(c) : Promise.resolve();
    },
    tela: function (c) {
      ctx = c;
      if (no) {
        // ao voltar de uma ficha, o nó é o mesmo; os ids estão de volta no documento depois do
        // replaceChildren do app, então o atualizar roda no próximo quadro
        requestAnimationFrame(atualizar);
        return no;
      }
      if (!aviso) {
        aviso = el("div", { class: "retrato carregando" }, el("p", { class: "nota", texto: "Abrindo o retrato…" }));
        carregar().then(ctx.redesenhar, function (e) {
          aviso.replaceChildren(el("div", { class: "erro", role: "alert" },
            el("span", { texto: (e && e.message) || "Não foi possível abrir o retrato." }),
            el("div", { class: "acoes" }, el("button", { type: "button", class: "botao botao-compacto",
              onclick: function () { aviso = null; ctx.redesenhar(); } }, "Tentar de novo"))));
        });
      }
      return aviso;
    },
  };
})();
