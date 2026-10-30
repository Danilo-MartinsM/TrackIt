/* API global de feedback usada pelos templates: cria avisos sem inserir conteúdo HTML
   do usuário e fornece um diálogo nativo acessível para confirmar ações importantes. */
(() => {
    function garantirRegiao() {
        // Reutilizar uma única região aria-live evita avisos duplicados no leitor de tela.
        let regiao = document.querySelector("[data-toast-region]");
        if (!regiao) {
            regiao = document.createElement("div");
            regiao.dataset.toastRegion = "";
            regiao.className = "toast-region";
            regiao.setAttribute("aria-live", "polite");
            regiao.setAttribute("aria-relevant", "additions");
            document.body.append(regiao);
        }
        return regiao;
    }

    function notificar(mensagem, tipo = "info", duracao = 3600) {
        // textContent trata a mensagem como texto e não interpreta conteúdo como marcação HTML.
        const toast = document.createElement("div");
        toast.className = `toast toast--${tipo}`;
        toast.setAttribute("role", tipo === "error" ? "alert" : "status");
        const texto = document.createElement("span");
        texto.className = "toast__message";
        texto.textContent = mensagem;
        const fechar = document.createElement("button");
        fechar.className = "toast__close";
        fechar.type = "button";
        fechar.setAttribute("aria-label", "Fechar aviso");
        fechar.textContent = "×";
        fechar.addEventListener("click", () => toast.remove());
        toast.append(texto, fechar);
        garantirRegiao().append(toast);
        window.setTimeout(() => toast.remove(), duracao);
    }

    function confirmar({ titulo, mensagem, confirmarTexto = "Confirmar", destrutiva = false, detalhes = [] }) {
        // O diálogo é montado no DOM para aceitar títulos, detalhes e estilos sem depender de alert() nativo.
        return new Promise(resolve => {
            const dialogo = document.createElement("dialog");
            dialogo.className = "confirm-dialog";
            dialogo.setAttribute("aria-labelledby", "confirm-title");
            const conteudo = document.createElement("div");
            conteudo.className = "confirm-dialog__content";
            const cabecalhoConteudo = document.createElement("header");
            cabecalhoConteudo.className = "confirm-dialog__header";
            const cabecalho = document.createElement("p");
            cabecalho.className = "confirm-dialog__eyebrow";
            cabecalho.textContent = destrutiva ? "Ação importante" : "Confirmação";
            const tituloElemento = document.createElement("h2");
            tituloElemento.id = "confirm-title";
            tituloElemento.textContent = titulo;
            const texto = document.createElement("p");
            texto.className = "confirm-dialog__message";
            texto.textContent = mensagem;
            const corpo = document.createElement("div");
            corpo.className = "confirm-dialog__body";
            const listaDetalhes = document.createElement("dl");
            listaDetalhes.className = "confirm-dialog__details";
            detalhes.forEach(([rotulo, valor]) => {
                if (!valor) return;
                const linha = document.createElement("div");
                linha.className = "confirm-dialog__detail";
                const termo = document.createElement("dt");
                termo.textContent = rotulo;
                const descricao = document.createElement("dd");
                descricao.textContent = valor;
                linha.append(termo, descricao);
                listaDetalhes.append(linha);
            });
            const acoes = document.createElement("div");
            acoes.className = "confirm-dialog__actions";
            const cancelar = document.createElement("button");
            cancelar.type = "button";
            cancelar.className = "confirm-dialog__button";
            cancelar.textContent = "Cancelar";
            const aceitar = document.createElement("button");
            aceitar.type = "button";
            aceitar.className = `confirm-dialog__button ${destrutiva ? "confirm-dialog__button--danger" : "confirm-dialog__button--primary"}`;
            aceitar.textContent = confirmarTexto;
            let finalizado = false;
            const concluir = valor => {
                if (finalizado) return;
                finalizado = true;
                dialogo.close();
                dialogo.remove();
                resolve(valor);
            };
            cancelar.addEventListener("click", () => concluir(false));
            aceitar.addEventListener("click", () => concluir(true));
            dialogo.addEventListener("cancel", evento => { evento.preventDefault(); concluir(false); });
            dialogo.addEventListener("click", evento => { if (evento.target === dialogo) concluir(false); });
            const rodape = document.createElement("footer");
            rodape.className = "confirm-dialog__footer";
            acoes.append(cancelar, aceitar);
            cabecalhoConteudo.append(cabecalho, tituloElemento);
            corpo.append(texto);
            if (listaDetalhes.childElementCount) corpo.append(listaDetalhes);
            rodape.append(acoes);
            conteudo.append(cabecalhoConteudo, corpo, rodape);
            dialogo.append(conteudo);
            document.body.append(dialogo);
            dialogo.showModal();
            cancelar.focus();
        });
    }

    window.uiFeedback = { notificar, confirmar };

    // Interceptar apenas logout permite confirmar a saída sem afetar submits de cadastro ou transferência.
    document.addEventListener("submit", async evento => {
        const formulario = evento.target;
        if (!(formulario instanceof HTMLFormElement) || !formulario.action.replace(/\/$/, "").endsWith("/logout")) return;
        evento.preventDefault();
        const autorizado = await confirmar({ titulo: "Sair da conta?", mensagem: "Você precisará entrar novamente para acessar sua área.", confirmarTexto: "Sair" });
        if (autorizado) formulario.submit();
    }, true);
})();
