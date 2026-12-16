/* Cópia de motion-neogen/assets/kit.js (dez/2026) para o motor de camadas do editor.
   Diferença: título, fita e a linha pequena do selo saem em Inter 800 (fonte padrão dos Reels);
   os números heróis de selo e adesivo continuam em Space Grotesk 700, a única exceção.
   Mudar este arquivo muda o hash de todas as camadas (o render é refeito). */
/* Kit de motion da NeoGen: cores do design system e elementos de colagem animados.
   Tudo depende só de t (segundos dentro da cena), para o render quadro a quadro bater com a prévia. */
const K = { grafite:'#1B1A18', primary:'#1F4FC8', marca:'#2F6BFF', rabisco:'#79A9FF',
            cimento:'#F5F3EF', papel:'#FCFAF6', branco:'#FFFFFF', sol:'#FFC93C',
            apoio:'#A9A7A3', apoioClaro:'#5F5D5A' };

/* progresso 0..1 de um elemento que começa em t0 e dura d segundos, em degraus de 12 fps */
const pr = (t, t0, d = 0.25) => Math.max(0, Math.min(1, (Math.floor(t * 12) / 12 - t0) / d));

/* carimbo: entra a 135% e bate no lugar em 2 quadros, já girado */
const carimbo = (t, t0, cx, cy, rot, corpo) => {
  const p = pr(t, t0, 0.17); if (p <= 0) return '';
  return `<g transform="translate(${cx} ${cy}) rotate(${rot}) scale(${1.35 - 0.35 * p})">${corpo}</g>`;
};

/* sobe: desliza 40 px de baixo e trava */
const sobe = (t, t0, corpo) => {
  const p = pr(t, t0, 0.17); if (p <= 0) return '';
  return `<g transform="translate(0 ${Math.round(40 * (1 - p))})" opacity="${p < 1 ? 0.6 : 1}">${corpo}</g>`;
};

/* traço que se desenha (trinca, rota, rabisco). attrs leva d, stroke e stroke-width */
const traco = (t, t0, d, attrs) =>
  `<path pathLength="1" stroke-dasharray="1 1" stroke-dashoffset="${1 - pr(t, t0, d)}" fill="none" ${attrs}/>`;

/* título em Inter 800, uma linha por item */
const titulo = (linhas, x, y, cor, tam = 128, ancora = 'start') =>
  `<text x="${x}" y="${y}" font-family="Inter" font-weight="800" font-size="${tam}" letter-spacing="-2" fill="${cor}" text-anchor="${ancora}">${linhas.map((l, i) => `<tspan x="${x}" dy="${i ? tam * 1.02 : 0}">${l}</tspan>`).join('')}</text>`;

/* fita de rótulo: caixa alta espaçada; gire com carimbo */
const fita = (texto, cor, corTexto, w) =>
  `<rect x="${-w / 2}" y="-38" width="${w}" height="76" fill="${cor}"/><text x="0" y="13" font-family="Inter" font-weight="800" font-size="36" letter-spacing="5" fill="${corTexto}" text-anchor="middle">${texto}</text>`;

/* pílula branca que imita interface do celular */
const pilula = (texto, w, ponto = K.marca) =>
  `<rect x="${-w / 2}" y="-44" width="${w}" height="88" rx="44" fill="${K.branco}"/><circle cx="${-w / 2 + 48}" cy="0" r="14" fill="${ponto}"/><text x="${-w / 2 + 80}" y="13" font-family="Inter" font-weight="600" font-size="36" fill="${K.grafite}">${texto}</text>`;

/* selo amarelo (o único lugar do amarelo-sol) */
const selo = (linhaPequena, numero, w = 520, h = 300) =>
  `<rect x="${-w / 2}" y="${-h / 2}" width="${w}" height="${h}" rx="16" fill="${K.sol}"/>` +
  (linhaPequena ? `<text x="0" y="${-h / 2 + 88}" font-family="Inter" font-weight="800" font-size="48" fill="${K.grafite}" text-anchor="middle">${linhaPequena}</text>` : '') +
  `<text x="0" y="${h / 2 - 54}" font-family="Space Grotesk" font-weight="700" font-size="170" letter-spacing="-6" fill="${K.grafite}" text-anchor="middle">${numero}</text>`;

/* adesivo redondo com número herói */
const adesivo = (numero, apoio, r = 250) =>
  `<circle r="${r}" fill="${K.sol}"/><text x="0" y="40" font-family="Space Grotesk" font-weight="700" font-size="${r * 0.8}" letter-spacing="-8" fill="${K.grafite}" text-anchor="middle">${numero}</text>` +
  (apoio ? `<text x="0" y="${r * 0.48}" font-family="Inter" font-weight="600" font-size="42" fill="${K.grafite}" text-anchor="middle">${apoio}</text>` : '');

/* texto de apoio em Inter, várias linhas */
const apoio = (linhas, x, y, cor = K.apoio, tam = 36, ancora = 'start') =>
  `<text x="${x}" y="${y}" font-family="Inter" font-weight="400" font-size="${tam}" fill="${cor}" text-anchor="${ancora}">${linhas.map((l, i) => `<tspan x="${x}" dy="${i ? tam * 1.33 : 0}">${l}</tspan>`).join('')}</text>`;

/* fundo com 500 px de sobra para a câmera */
const fundo = cor => `<rect x="-500" y="-500" width="2080" height="2920" fill="${cor}"/>`;

/* logo oficial (SVG do design system, sem filtro e sem recolorir), w = largura em px */
const logo = (x, y, w) => {
  const [, , vw, vh] = LOGO_VB.split(/\s+/).map(Number);
  return `<svg x="${x}" y="${y}" width="${w}" height="${Math.round(w * vh / vw)}" viewBox="${LOGO_VB}">${LOGO}</svg>`;
};
