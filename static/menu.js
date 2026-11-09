/* Abre e fecha o menu de _menu.html. Enquanto fechado, ele fica inerte para que
   o teclado e os leitores de tela não entrem em um painel fora da área visível. */
function definirMenuAberto(aberto) {
    const menu = document.getElementById("menuPrincipal");
    menu.classList.toggle("-translate-x-full", !aberto);
    menu.inert = !aberto;
    document.getElementById("menuFundo").classList.toggle("hidden", !aberto);
    document.getElementById("botaoMenu").setAttribute("aria-expanded", String(aberto));
}

function abrirMenu() {
    definirMenuAberto(true);
    document.getElementById("fecharMenuBotao").focus();
}

function fecharMenu() {
    if (document.getElementById("menuPrincipal").inert) return;
    definirMenuAberto(false);
    document.getElementById("botaoMenu").focus();
}

document.addEventListener("keydown", evento => {
    if (evento.key === "Escape") fecharMenu();
});
