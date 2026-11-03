// Gera static/icones.css só com os ícones usados nas telas, sem baixar a fonte
// inteira do Font Awesome. Rode por meio de `npm run build:css`.
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

// O Font Awesome 6 publica o SVG com o nome atual; aqui ficam os nomes antigos em uso.
const NOMES_ANTIGOS = { "exchange-alt": "right-left" };

const raiz = join(import.meta.dirname, "..");
const pastaSvg = join(raiz, "node_modules", "@fortawesome", "fontawesome-free", "svgs");

function arquivosComIcones() {
    const nomes = (pasta, extensao) => readdirSync(join(raiz, pasta))
        .filter(nome => nome.endsWith(extensao))
        .map(nome => join(raiz, pasta, nome));
    return [...nomes("templates", ".html"), ...nomes("static", ".js")];
}

function regraDoIcone(estilo, nome) {
    const svg = readFileSync(join(pastaSvg, estilo, `${NOMES_ANTIGOS[nome] ?? nome}.svg`), "utf8");
    const largura = Number(svg.match(/viewBox="0 0 (\d+) \d+"/)[1]);
    const altura = Number(svg.match(/viewBox="0 0 \d+ (\d+)"/)[1]);
    const caminho = svg.match(/<path d="([^"]+)"/)[1];
    const dados = encodeURIComponent(
        `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 ${largura} ${altura}'><path d='${caminho}'/></svg>`
    ).replace(/%20/g, " ").replace(/%2F/g, "/").replace(/%3D/g, "=").replace(/%3A/g, ":").replace(/%2C/g, ",").replace(/%27/g, "'");
    const proporcao = Number((largura / altura).toFixed(3));
    return `    .fa-${estilo}.fa-${nome} { --icone: url("data:image/svg+xml,${dados}"); width: ${proporcao}em; }`;
}

const icones = new Set();
for (const arquivo of arquivosComIcones()) {
    for (const [, estilo, nome] of readFileSync(arquivo, "utf8").matchAll(/fa-(solid|regular) fa-([a-z0-9-]+)/g)) {
        icones.add(`${estilo} ${nome}`);
    }
}

const regras = [...icones].sort().map(icone => regraDoIcone(...icone.split(" ")));
writeFileSync(join(raiz, "static", "icones.css"), `/*! Ícones: Font Awesome Free 6.7.2, CC BY 4.0, https://fontawesome.com/license/free */
/* Arquivo gerado por scripts/gerar_icones.mjs; não edite à mão. */
@layer base {
    .fa-solid, .fa-regular {
        display: inline-block;
        height: 1em;
        vertical-align: -.125em;
        background-color: currentColor;
        -webkit-mask: var(--icone) center / contain no-repeat;
        mask: var(--icone) center / contain no-repeat;
    }
${regras.join("\n")}
}
`);
console.log(`${regras.length} ícones gerados em static/icones.css`);
