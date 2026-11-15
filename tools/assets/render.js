// Рендер карточек для доски и листа преподавателя. Вызывается из tools/build.py.
(function () {
  const MACROS = {
    "\\tg": "\\operatorname{tg}",
    "\\ctg": "\\operatorname{ctg}",
    "\\arctg": "\\operatorname{arctg}",
    "\\arcctg": "\\operatorname{arcctg}",
  };

  let errors = [];

  function escapeHtml(s) {
    return s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  }

  function renderMath(tex, display, where) {
    // Русская запись: запятая между цифрами — десятичная, без пробела после неё.
    const src = tex.replace(/(\d),(?=\d)/g, "$1{,}");
    try {
      return katex.renderToString(src, {
        displayMode: display,
        throwOnError: true,
        strict: "ignore",
        macros: { ...MACROS },
      });
    } catch (e) {
      errors.push({ where, tex, message: String(e.message || e) });
      return `<span class="tex-error">${escapeHtml(tex)}</span>`;
    }
  }

  function mdToHtml(src, where) {
    const stash = [];
    const keep = (html) => `MATHPH${stash.push(html) - 1}END`;
    let s = src.replace(/\\\$/g, "ESCDOLLARPH");
    s = s.replace(/\$\$([\s\S]+?)\$\$/g, (_, t) => keep(renderMath(t.trim(), true, where)));
    s = s.replace(/\$((?:\\.|[^$\\])+?)\$/g, (_, t) => keep(renderMath(t.trim(), false, where)));
    let html = marked.parse(s, { gfm: true, breaks: true });
    // Отдельная строка с $$...$$ не должна оборачиваться в абзац.
    html = html.replace(/<p>\s*MATHPH(\d+)END\s*<\/p>/g, (m, i) =>
      stash[i].includes("katex-display") ? stash[i] : m
    );
    // Выносная формула сама даёт отступы — убираем переносы строк вокруг неё.
    html = html.replace(/(?:<br>\s*)?MATHPH(\d+)END(?:\s*<br>)?/g, (m, i) =>
      stash[i].includes("katex-display") ? stash[i] : m
    );
    html = html.replace(/MATHPH(\d+)END/g, (_, i) => stash[i]);
    return html.replace(/ESCDOLLARPH/g, "$");
  }

  function cardHead(c) {
    const title = c.title ? `<span class="card-title">${mdInline(c.title, c.label)}</span>` : "";
    return `<div class="card-head"><span class="badge">${mdInline(c.label, c.label)}</span>${title}</div>`;
  }

  function mdInline(src, where) {
    return mdToHtml(src, where).replace(/^<p>([\s\S]*)<\/p>\s*$/, "$1");
  }

  async function settle() {
    document.body.offsetHeight;
    await Promise.all([...document.images].map((img) => img.decode().catch(() => {})));
    await document.fonts.ready;
  }

  window.validateMaterials = function (data) {
    errors = [];
    mdToHtml(data.title || "", "заголовок документа");
    for (const c of data.cards) {
      mdToHtml(c.fullLabel, c.label);
      mdToHtml(c.md, c.label);
      for (const field of c.teacher) {
        mdToHtml(field.md, `${c.label} — ${field.name}`);
      }
    }
    return { errors };
  };

  window.renderBoard = async function (data) {
    errors = [];
    document.body.className = "board";
    const root = document.getElementById("root");
    root.innerHTML = "";
    const els = data.cards.map((c) => {
      const el = document.createElement("div");
      el.className = `card kind-${c.kind}`;
      el.style.width = c.width + "px";
      el.innerHTML = cardHead(c) + `<div class="card-body">${mdToHtml(c.md, c.label)}</div>`;
      root.appendChild(el);
      return el;
    });
    await settle();
    const rects = [];
    let y = data.margin;
    for (const el of els) {
      const h = Math.ceil(el.getBoundingClientRect().height);
      el.style.top = y + "px";
      el.style.left = data.margin + "px";
      el.style.height = h + "px";
      rects.push({ x: data.margin, y, width: parseInt(el.style.width), height: h });
      y += h + data.margin;
    }
    root.style.height = y + "px";
    return { rects, errors };
  };

  window.renderTeacher = async function (data) {
    errors = [];
    document.body.className = "teacher";
    const root = document.getElementById("root");
    const parts = [];
    parts.push(`<h1>${mdInline(data.title || "Материалы", "заголовок")}</h1>`);
    if (data.meta) parts.push(`<div class="meta">${escapeHtml(data.meta)}</div>`);

    const items = data.cards.filter((c) => c.kind === "task" || c.kind === "example" || c.teacher.length);
    parts.push(`<h2>Условия</h2>`);
    for (const c of items) {
      parts.push(
        `<div class="t-item"><div class="t-label">${mdInline(c.fullLabel, c.label)}</div>` +
          `<div class="t-body">${mdToHtml(c.md, c.label)}</div></div>`
      );
    }
    const withAnswers = items.filter((c) => c.teacher.length);
    if (withAnswers.length) {
      parts.push(`<h2 class="answers">Ответы и решения</h2>`);
      for (const c of withAnswers) {
        const rows = c.teacher
          .map((t) => `<div class="t-field">${mdToHtml(`**${t.name}:** ${t.md}`, c.label)}</div>`)
          .join("");
        parts.push(`<div class="t-item"><div class="t-label">${mdInline(c.fullLabel, c.label)}</div>${rows}</div>`);
      }
    }
    root.innerHTML = parts.join("\n");
    await settle();
    return { errors };
  };
})();
