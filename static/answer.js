// Turns an /ask response into HTML. No DOM access, so tests can run it in Node
// (tests/test_answer_rendering.py). Everything from the response is escaped
// before any markup is added.
(function (root) {

    function escapeHtml(text) {
        return String(text)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    // Supports ``` blocks, `inline code`, **bold** and [file:start-end] tags.
    // The first citedCount sources are the cited ones; a tag becomes a chip
    // carrying that source's position in the list.
    function renderAnswer(text, sources, citedCount) {
        const numbers = new Map();
        sources.slice(0, citedCount).forEach((source, i) => {
            numbers.set(escapeHtml(source), i + 1);
        });

        // Finished markup is set aside so later rules cannot rewrite it.
        const kept = [];
        const keep = html => "\u0000" + (kept.push(html) - 1) + "\u0000";

        const chip = (tag, label) => {
            const n = numbers.get(label);
            return n
                ? keep(`<a class="cite" href="#source-${n}" title="${label}">${n}</a>`)
                : tag;
        };

        let html = escapeHtml(String(text).replace(/\u0000/g, ""));

        html = html.replace(/```[^\n`]*\n([\s\S]*?)```/g,
            (match, code) => keep(`<pre><code>${code}</code></pre>`));
        // A tag the model wrapped in backticks is still a citation.
        html = html.replace(/`\[([^\[\]`\n]+:\d+-\d+)\]`/g, chip);
        html = html.replace(/`([^`\n]+)`/g,
            (match, code) => keep(`<code>${code}</code>`));
        html = html.replace(/\[([^\[\]\n]+:\d+-\d+)\]/g, chip);
        html = html.replace(/\*\*(?=\S)([^\n]*?\S)\*\*/g, "<strong>$1</strong>");

        return html.replace(/\u0000(\d+)\u0000/g, (match, i) => kept[Number(i)]);
    }

    // sources arrive ordered by the server: cited first, in citation order.
    function renderSources(sources, citedCount) {
        if (!sources.length) {
            return { title: "Sources", html: '<div class="empty">No sources returned.</div>' };
        }

        const cited = sources.slice(0, citedCount).map((source, i) =>
            `<span class="source" id="source-${i + 1}"><b>${i + 1}</b> ${escapeHtml(source)}</span>`);
        const others = sources.slice(citedCount).map(source =>
            `<span class="source uncited">${escapeHtml(source)}</span>`);

        // Nothing cited: these were searched, they do not support the answer.
        if (!cited.length) {
            return { title: "Retrieved chunks (not cited)", html: others.join("") };
        }

        const rest = others.length
            ? '<div class="uncited-label">Also retrieved, not cited</div>' + others.join("")
            : "";
        return { title: "Sources", html: cited.join("") + rest };
    }

    const api = { escapeHtml, renderAnswer, renderSources };
    if (typeof module !== "undefined") module.exports = api;
    else Object.assign(root, api);

})(this);
