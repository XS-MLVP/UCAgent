/* Render workspace files in the dashboard and on standalone CMD pages. */
"use strict";

window.UCAgentFilePreview = (() => {
  const assetPath = new URL(document.currentScript.src).pathname;
  const prefix = assetPath.slice(0, -"/static/share/file-preview.js".length);
  const markdownExts = new Set(["md", "markdown"]);
  const imageExts = new Set(["png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "bmp"]);
  const htmlExts = new Set(["html", "htm"]);
  const languages = {py:"python", js:"javascript", ts:"typescript", css:"css",
    json:"json", yaml:"yaml", yml:"yaml", sh:"bash", bash:"bash", zsh:"bash",
    v:"verilog", sv:"verilog", c:"c", h:"c", cpp:"cpp", hpp:"cpp",
    java:"java", rs:"rust", go:"go", rb:"ruby", scala:"scala", lua:"lua",
    toml:"toml", xml:"xml"};

  /** Apply the current workspace selection to a local URL. */
  function selectWorkspace(url, workspace) {
    if (workspace && !url.searchParams.has("sub_workspace")) {
      url.searchParams.set("sub_workspace", workspace);
    }
    return url.pathname + url.search + url.hash;
  }

  /** Build a raw or rendered URL relative to this CMD service. */
  function fileUrl(path, workspace, raw = false) {
    const encodedPath = path.split("/").map(encodeURIComponent).join("/");
    return selectWorkspace(new URL(prefix + (raw ? "/workspace/" : "/view/") + encodedPath, location.origin), workspace);
  }

  /** Render source text with its line numbers and supported syntax highlighting. */
  function renderCode(root, content, extension) {
    const wrap = document.createElement("div");
    wrap.className = "view-wrap";
    const gutter = document.createElement("div");
    gutter.className = "view-gutter";
    gutter.setAttribute("aria-hidden", "true");
    gutter.textContent = content.split("\n").map((line, index) => index + 1).join("\n");
    const pre = document.createElement("pre");
    pre.className = "file-code";
    pre.tabIndex = 0;
    pre.textContent = content;
    const language = languages[extension];
    if (language && window.hljs?.getLanguage(language)) {
      pre.innerHTML = window.hljs.highlight(content, {language, ignoreIllegals: true}).value;
    }
    pre.onscroll = () => { gutter.scrollTop = pre.scrollTop; };
    wrap.append(gutter, pre);
    root.replaceChildren(wrap);
  }

  /** Collapse YAML blocks so large examples do not crowd the rendered document. */
  function collapseMarkdownYamlBlocks(root) {
    root.querySelectorAll("pre > code").forEach(code => {
      if (!code.classList.contains("language-yaml") && !code.classList.contains("language-yml")) return;
      const pre = code.parentElement;
      if (pre.parentElement?.classList.contains("md-yaml-block")) return;
      const details = document.createElement("details");
      details.className = "md-yaml-block";
      const summary = document.createElement("summary");
      summary.textContent = "YAML";
      pre.replaceWith(details);
      details.append(summary, pre);
    });
  }

  const markdownTags = new Set(("a abbr b blockquote br caption code dd del details div dl dt em h1 h2 h3 h4 h5 h6 " +
    "hr i img input kbd li mark ol p pre s small span strong sub summary sup table tbody td th thead tr ul").split(" "));
  const markdownAttrs = new Set(("alt checked colspan disabled height href id name open " +
    "rowspan src start title type width align class").split(" "));
  const blockedTags = new Set(["embed", "iframe", "object", "script", "style", "template"]);

  /** Scroll to a fragment within a rendered document, including explicit Markdown anchors. */
  function scrollToFragment(root, hash) {
    if (!hash) return;
    let id;
    try { id = decodeURIComponent(hash.slice(1)); }
    catch { return; }
    const target = Array.from(root.querySelectorAll("[id]")).find(element => element.id === id);
    target?.scrollIntoView();
  }

  /** Render Markdown and resolve local references from the source file's directory. */
  function renderMarkdown(root, content, {path = "", workspace = "", inline = false} = {}) {
    const article = document.createElement("article");
    article.className = "file-markdown";
    const template = document.createElement("template");
    try { template.innerHTML = window.marked.parse(content); }
    catch {
      const pre = document.createElement("pre");
      pre.textContent = content;
      article.append(pre);
    }

    // Filter in an inert template before attaching workspace-authored HTML to the page.
    const base = new URL("/" + path.split("/").map(encodeURIComponent).join("/"), location.origin);
    for (const element of template.content.querySelectorAll("*")) {
      const tag = element.localName;
      if (element.namespaceURI !== "http://www.w3.org/1999/xhtml" || blockedTags.has(tag)) {
        element.remove();
        continue;
      }
      if (!markdownTags.has(tag)) {
        element.replaceWith(...element.childNodes);
        continue;
      }
      for (const attribute of Array.from(element.attributes)) {
        if (!markdownAttrs.has(attribute.name) || (attribute.name === "class" && tag !== "code")) {
          element.removeAttribute(attribute.name);
        }
      }
      if (tag === "input") {
        element.type = "checkbox";
        element.disabled = true;
      }
      if (tag === "a" && !element.id && element.getAttribute("name")) {
        element.id = element.getAttribute("name");
      }
      element.removeAttribute("name");

      // Only anchors and images need URL attributes in the rendered document.
      const attribute = tag === "a" ? "href" : tag === "img" ? "src" : "";
      if (attribute !== "href") element.removeAttribute("href");
      if (attribute !== "src") element.removeAttribute("src");
      const reference = attribute && element.getAttribute(attribute)?.trim();
      if (!reference) continue;
      if (tag === "a" && reference.startsWith("#")) {
        if (inline) {
          element.addEventListener("click", event => {
            event.preventDefault();
            scrollToFragment(article, reference);
          });
        }
        continue;
      }

      let url;
      try { url = new URL(reference, base); }
      catch {
        element.removeAttribute(attribute);
        continue;
      }
      if (!["http:", "https:", ...(tag === "a" ? ["mailto:", "tel:"] : [])].includes(url.protocol)) {
        element.removeAttribute(attribute);
        continue;
      }

      const networkLink = /^(?:[a-z][a-z\d+.-]*:|\/\/)/i.test(reference);
      const relative = !networkLink && !reference.startsWith("/");
      const waveform = tag === "a" && url.origin === location.origin
        && url.pathname === "/wave/" && url.searchParams.has("meta");
      const rawLink = !networkLink && !relative && url.pathname.startsWith("/workspace/");
      const previewLink = !networkLink && !relative && url.pathname.startsWith("/view/");
      const localFile = !networkLink && path && url.origin === location.origin;
      if (waveform || rawLink || previewLink) {
        url.pathname = prefix + url.pathname;
        element.setAttribute(attribute, selectWorkspace(url, workspace));
      } else if (localFile) {
        url.pathname = prefix + (tag === "img" ? "/workspace" : "/view") + url.pathname;
        element.setAttribute(attribute, selectWorkspace(url, workspace));
      } else {
        element.setAttribute(attribute, url.href);
      }

      if (tag === "a" && (waveform || localFile)) {
        element.target = "_blank";
        element.rel = "noopener noreferrer";
      }
    }
    article.append(template.content);
    const ids = new Set(Array.from(article.querySelectorAll("[id]"), element => element.id));
    for (const heading of article.querySelectorAll("h1,h2,h3,h4,h5,h6")) {
      if (heading.id) continue;
      const slug = heading.textContent.toLowerCase().trim().replace(/[^\p{L}\p{M}\p{N}_ -]/gu, "").replace(/ /g, "-");
      if (!slug) continue;
      let id = slug;
      for (let suffix = 1; ids.has(id); suffix++) id = slug + "-" + suffix;
      heading.id = id;
      ids.add(id);
    }
    collapseMarkdownYamlBlocks(article);
    root.replaceChildren(article);
    if (!inline) scrollToFragment(article, location.hash);
  }

  /** Embed native image or HTML rendering at the raw workspace URL. */
  function renderMedia(root, kind, path, name, workspace, subRoot) {
    if (kind === "image") {
      const image = document.createElement("img");
      image.className = "file-image";
      image.alt = name;
      image.src = fileUrl(path, workspace, true);
      root.replaceChildren(image);
    } else {
      const frame = document.createElement("iframe");
      frame.className = "file-frame";
      frame.title = name;
      frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-popups");
      // HTML subresources resolve from the physical workspace path and inherit no query.
      frame.src = fileUrl(workspace && subRoot ? subRoot + "/" + path : path, "", true);
      root.replaceChildren(frame);
    }
  }

  const page = document.getElementById("file-preview");
  if (page) {
    const {path, kind, extension, subRoot} = page.dataset;
    const url = new URL(location.href);
    const workspace = url.searchParams.get("sub_workspace") || "";
    // Forward only the browser's query. A Global proxy adds private actor selectors upstream.
    document.getElementById("file-preview-raw").search = url.search;
    if (kind === "image" || kind === "html") {
      renderMedia(page, kind, path, document.title, workspace, subRoot);
    } else {
      const endpoint = new URL(prefix + "/api/file", location.origin);
      endpoint.searchParams.set("path", path);
      fetch(selectWorkspace(endpoint, workspace)).then(async response => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || "Unable to read file");
        if (kind === "markdown") renderMarkdown(page, data.content, {path, workspace});
        else renderCode(page, data.content, extension);
      }).catch(error => {
        page.textContent = error.message;
        page.setAttribute("role", "alert");
      });
    }
  }

  return {prefix, fileUrl, markdownExts, imageExts, htmlExts, renderCode, renderMarkdown, renderMedia};
})();
