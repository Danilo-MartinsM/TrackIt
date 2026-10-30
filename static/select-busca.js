(() => {
    // Transforma selects marcados com data-busca em combobox pesquisável, mantendo
    // o select original como fonte do valor que os formulários e scripts submetem.
    function aprimorarSelect(select) {
        if (select.dataset.aprimorado === "true") return;
        select.dataset.aprimorado = "true";

        const opcoes = [...select.options].filter(opcao => opcao.value !== "");
        const placeholder = select.options[0]?.textContent || "Selecione uma opção";
        const valorInicial = select.value ? (select.selectedOptions[0]?.textContent || "") : "";
        const eraObrigatorio = select.required;
        select.required = false;
        select.classList.add("select-original-escondido");

        const recipiente = document.createElement("div");
        recipiente.className = "select-busca relative mt-2";
        const entrada = document.createElement("input");
        entrada.type = "search";
        entrada.autocomplete = "off";
        entrada.placeholder = placeholder;
        entrada.value = valorInicial;
        entrada.className = "select-busca-entrada";
        entrada.setAttribute("role", "combobox");
        entrada.setAttribute("aria-autocomplete", "list");
        entrada.setAttribute("aria-expanded", "false");
        entrada.required = eraObrigatorio;
        const seta = document.createElement("span");
        seta.className = "select-busca-seta";
        seta.innerHTML = '<i class="fa-solid fa-chevron-down"></i>';
        const lista = document.createElement("div");
        lista.className = "select-busca-lista hidden";
        lista.setAttribute("role", "listbox");

        // Atualize primeiro o select original; ele continua sendo a referência para validação e submit.
        function selecionar(opcao) {
            select.value = opcao.value;
            entrada.value = opcao.textContent;
            entrada.setCustomValidity("");
            select.dispatchEvent(new Event("change", { bubbles: true }));
            fechar();
        }

        // Reconstrua a lista com textContent para não interpretar nomes cadastrados como HTML.
        function renderizar(filtro = "") {
            lista.replaceChildren();
            const correspondentes = opcoes.filter(opcao => opcao.textContent.toLowerCase().includes(filtro.trim().toLowerCase()));
            if (!correspondentes.length) {
                const vazio = document.createElement("p");
                vazio.className = "select-busca-vazio";
                vazio.textContent = "Nenhuma opção encontrada";
                lista.append(vazio);
            } else {
                correspondentes.forEach(opcao => {
                    const item = document.createElement("button");
                    item.type = "button";
                    item.className = "select-busca-opcao";
                    item.textContent = opcao.textContent;
                    item.setAttribute("role", "option");
                    item.setAttribute("aria-selected", String(opcao.value === select.value));
                    item.addEventListener("click", () => selecionar(opcao));
                    lista.append(item);
                });
            }
        }

        function abrir() {
            // Reabrir mostra todas as opções; o texto da opção escolhida serve só de rótulo, não como filtro.
            renderizar();
            lista.classList.remove("hidden");
            entrada.setAttribute("aria-expanded", "true");
        }

        function fechar() {
            lista.classList.add("hidden");
            entrada.setAttribute("aria-expanded", "false");
        }

        entrada.addEventListener("focus", abrir);
        entrada.addEventListener("click", abrir);
        entrada.addEventListener("input", () => {
            select.value = "";
            entrada.setCustomValidity("");
            renderizar(entrada.value);
            lista.classList.remove("hidden");
            entrada.setAttribute("aria-expanded", "true");
        });
        entrada.addEventListener("keydown", evento => {
            if (evento.key === "Escape") fechar();
            if (evento.key === "Enter" && !lista.classList.contains("hidden")) {
                evento.preventDefault();
                const primeiraOpcao = lista.querySelector("[role='option']");
                if (primeiraOpcao) primeiraOpcao.click();
            }
        });
        select.addEventListener("change", () => {
            const selecionada = select.selectedOptions[0];
            entrada.value = selecionada?.value ? selecionada.textContent : "";
        });
        const formulario = select.closest("form");
        // Como o select original fica oculto, mover a mensagem nativa para a entrada visível.
        formulario?.addEventListener("submit", evento => {
            if (eraObrigatorio && !select.value) {
                entrada.setCustomValidity("Escolha uma opção da lista.");
                entrada.reportValidity();
                evento.preventDefault();
            }
        }, true);
        document.addEventListener("click", evento => {
            if (!recipiente.contains(evento.target)) fechar();
        });

        select.parentNode.insertBefore(recipiente, select);
        recipiente.append(entrada, seta, lista, select);
    }

    document.addEventListener("DOMContentLoaded", () => {
        document.querySelectorAll("select[data-busca]").forEach(aprimorarSelect);
    });
})();
