'use strict';

// SVG の図版だけを扱う。画面状態や書誌情報、翻訳には依存しない。
const paperArt = (() => {
  function vector(parent, tag, attrs) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
    parent.append(node);
    return node;
  }

  function icon(parent, name) {
    const svg = vector(parent, 'svg', {class: 'icon', 'aria-hidden': 'true'});
    vector(svg, 'use', {href: '#' + name});
  }

  // 数式から面を奥の列から順に描いて、山の向こう側の格子を隠す。
  function drawSurface(area) {
    const point = (u, v) => {
      const peak = (x, y, width) => Math.exp(-width * (x * x + y * y));
      const height = 99 * peak(u - .26, v + .19, 4.4) + 69 * peak(u + .59, v - .37, 7)
        - 31 * peak(u + .01, v - .44, 8) + 8 * Math.sin(3 * u + 4 * v);
      return [244 + 156 * u + 76 * v, 136 - 25 * u + 43 * v - height].map(x => +x.toFixed(1));
    };
    const path = (parent, d, stroke, width, options = {}) => vector(parent, 'path', {
      d, fill: 'none', stroke, 'stroke-width': width, ...options,
    });
    const dot = (parent, [cx, cy], r, fill) => vector(parent, 'circle', {cx, cy, r, fill});
    const accent = '#ba442e';
    const ink = '#444b41';
    const paper = '#faf9f4';
    const grid = vector(area, 'g', {opacity: '.65'});
    for (let i = 0; i < 28; i++) {
      for (let k = 0; k < 11; k++) {
        if ((i - 14) ** 2 + 1.4 * (k - 6) ** 2 < 200) dot(grid, [27 + 16 * i, 29 + 16 * k], .85, '#b6b1a2');
      }
    }
    path(area, 'M18 153 155 50 304 148 422 40 477 122M83 51 155 50 252 16 422 40M252 16 304 148', '#9c907f', .78, {'stroke-dasharray':'3 4'});
    path(area, 'M83 50V189 M422 40V165 M252 16V208', '#aba591', .65, {'stroke-dasharray':'2 3'});
    const rows = 36, cols = 50;
    const line = j => Array.from({length: cols + 1}, (_, i) => point(i * 2 / cols - 1, j * 2 / rows - 1));
    let previous = line(0);
    for (let j = 1; j <= rows; j++) {
      const row = line(j);
      const outline = 'M' + previous.join('L') + 'L' + [...row].reverse().join('L') + 'Z';
      path(area, outline, ink, .52, {fill: paper, 'stroke-linejoin': 'round'});
      let segments = '';
      for (let i = 1; i < cols; i++) segments += 'M' + previous[i] + 'L' + row[i];
      path(area, segments, ink, .66);
      previous = row;
    }
    const nodes = [point(-.6,.38), point(.23,-.18), point(.65,.65), point(-.1,.85), [422,40], [83,51], [252,16]];
    path(area, 'M' + [nodes[5], nodes[0], nodes[1], nodes[4], nodes[2], nodes[3], nodes[0]].join('L'), accent, .86, {'stroke-opacity': .82});
    for (const [i, xy] of nodes.entries()) {
      dot(area, xy, i < 3 ? 5 : 3.6, paper);
      dot(area, xy, i < 3 ? 4 : 2.8, accent);
    }
  }

  // カバーは分野別の図版。PDFからの描画や外部サムネイル取得は行わない。
  function cover(theme) {
    const holder = document.createElement('div');
    holder.className = 'art';
    const svg = vector(holder, 'svg', {viewBox: '0 0 90 120', 'aria-hidden': 'true'});
    const [bg, ink] = theme === 'network' ? ['#e9dcd0', '#a4442d']
      : theme === 'computer' ? ['#dce5e1', '#30595b']
      : theme === 'books' ? ['#e6e1cf', '#785931'] : ['#e3e5eb', '#465776'];
    vector(svg, 'rect', {width: 90, height: 120, fill: bg});
    const lines = vector(svg, 'g', {stroke: ink, fill: 'none', 'stroke-width': .7});
    vector(lines, 'path', {d: 'M9 11H81M9 16H38M9 20H30M9 108H81M9 104H21'});
    if (theme === 'network') {
      const points = [[14,64],[25,40],[53,33],[77,54],[66,83],[33,92],[38,60],[55,69],[20,81],[62,48]];
      for (const edge of ['0123450','061932','5627','874','6796','468','379','58']) {
        vector(lines, 'path', {d:'M' + [...edge].map(i => points[i]).join('L')});
      }
      points.forEach(([cx,cy],i) => vector(svg, 'circle', {cx,cy,r: i%3===0 ? 3.5 : 2.2, fill:ink, stroke:bg,'stroke-width':1}));
    } else if (theme === 'computer') {
      for (let i = 0; i < 20; i++) vector(lines, 'ellipse', {cx:45,cy:63,rx:12,ry:32,transform:'rotate(' + (i*9) + ' 45 63)'});
    } else {
      for (let i = 0; i < 10; i++) vector(lines, 'path', {d: 'M14 ' + (53 + 3.8*i) + 'l32-18 30 10-32 18z', fill:bg});
    }
    return holder;
  }

  return {icon, drawSurface, cover};
})();
