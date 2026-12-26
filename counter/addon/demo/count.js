let clicks = 0;
window.addEventListener("click", () => {
  document.querySelector("output").textContent = `原页收到 ${++clicks} 次点击`;
}, true);
