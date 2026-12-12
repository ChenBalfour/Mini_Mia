const tabs = document.querySelectorAll(".tab");
tabs.forEach(tab => tab.addEventListener("click", () => {
  for (const button of tabs) {
    button.setAttribute("aria-pressed", button === tab);
    document.getElementById(button.getAttribute("aria-controls")).hidden = button !== tab;
  }
}));
const guide = document.querySelector("#guide");
document.querySelector("#help").onclick = () => guide.showModal();
guide.onclick = event => {
  const box = guide.getBoundingClientRect();
  if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) guide.close();
};

// A static translucent fold. Redraw only when the header changes size.
const canvas = document.querySelector("#silk");
function drawSilk() {
  const scale = Math.min(devicePixelRatio, 2);
  canvas.width = canvas.clientWidth * scale;
  canvas.height = canvas.clientHeight * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(canvas.width / 1100, canvas.height / 280);
  for (let layer = 0; layer < 3; layer++) {
    const ink = ctx.createLinearGradient(100, 0, 1100, 60);
    const palette = [
      ["#ffffff","#a8c5fa","#fff","#c5d7ff","#c0cff8"],
      ["#bad6fc","#e7faff","#86b0fa","#d8dfff","#b6caff"],
      ["#d4e6ff","#aecfff","#fff","#86acfc","#fff"],
    ][layer];
    palette.forEach((c, i) => ink.addColorStop(i/4, c));
    ctx.strokeStyle = ink;
    for (let i = 0; i <= 120; i++) {
      const t = i/120;
      ctx.globalAlpha = .08 + .27 * (1-t)**2;
      ctx.lineWidth = 1.6;
      if (i === 0) {
        ctx.globalAlpha = .8;
        ctx.strokeStyle = "white";
      } else ctx.strokeStyle = ink;
      ctx.beginPath();
      ctx.moveTo(0, 238 + 130*t);
      if (layer === 0) {
        ctx.bezierCurveTo(360,285,390,20+182*t,669,136+64*t);
        ctx.bezierCurveTo(856,215+58*t,998,130+62*t,1100,122+67*t);
      } else if (layer === 1) {
        ctx.bezierCurveTo(240,94+100*t,425,245+95*t,641,194+93*t);
        ctx.bezierCurveTo(798,157+123*t,894,50+106*t,1100,113+65*t);
      } else {
        ctx.bezierCurveTo(321,259-113*t,466,141+201*t,642,200+42*t);
        ctx.bezierCurveTo(838,262-64*t,905,114-131*t,1100,75-109*t);
      }
      ctx.stroke();
    }
  }
}
new ResizeObserver(drawSilk).observe(canvas);
