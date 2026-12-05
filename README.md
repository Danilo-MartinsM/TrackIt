# TrackIt — Gestão e rastreabilidade de equipamentos de TI

Sistema web em produção para gestão e rastreabilidade de equipamentos de TI e patrimônio multiunidade: onde está cada equipamento, com quem, por onde passou e quem autorizou.

**App no ar:** https://trackit-app.duckdns.org
**Portfólio:** https://danilo-martinsm.github.io/

## O que faz
- QR Code por item, histórico de movimentações e auditoria
- Controle de acesso por papéis (administrador, supervisor, funcionário)
- Relatórios em Excel/CSV, backup e restauração
- Autenticação por PIN pessoal e senha administrativa

## Tecnologias
Python, FastAPI, SQLite, Docker, Tailwind CSS, Jinja

## Como rodar
Para publicar em VM com Docker, siga o roteiro em DEPLOY_ORACLE.md. Para manutenção, veja OPERACAO_VM_ORACLE.md. Testes: python -m unittest discover -s tests -v

# TrackIT

## Organização do código

`main.py` monta a aplicação e conecta seus módulos. As rotas ficam em
`trackit/routers/`, separadas por assunto: cadastros, transferências, páginas,
relatórios, equipamentos, autenticação, sessões e backups. Regras reutilizadas
ficam em `trackit/security.py` e `trackit/services.py`; configurações, templates
e migrações do esquema têm módulos próprios em `trackit/`. Os modelos, schemas
e a configuração SQLAlchemy continuam nos arquivos de mesmo nome na raiz.

Ao adicionar uma rota, coloque-a no roteador do assunto correspondente e
registre esse roteador em `criar_aplicacao()` no `main.py`. Regras usadas por
mais de uma rota devem ficar em `security.py` ou `services.py`.

## Configuração para execução

Para publicar a aplicação em uma VM Oracle com Docker, siga o roteiro em
[DEPLOY_ORACLE.md](DEPLOY_ORACLE.md). Ele configura HTTPS, SQLite persistente,
importação inicial do banco e cópias de segurança. Depois da instalação, use
[OPERACAO_VM_ORACLE.md](OPERACAO_VM_ORACLE.md) como referência de comandos para
manutenção, atualização e diagnóstico da VM.

### Estilos com Tailwind CSS

O Tailwind é instalado localmente como dependência de desenvolvimento e gera
`static/tailwind.css`, já minificado e servido pelo próprio TrackIT. Os
templates não carregam o CDN nem precisam de JavaScript do Tailwind no navegador.
O arquivo compilado inclui as classes usadas pelos templates e a camada visual
do sistema (`site-theme.css`). Ícones e fonte também são servidos pelo próprio
sistema: `npm run build:css` gera `static/icones.css` só com os ícones `fa-*`
usados nas telas, e a fonte Inter fica em `static/fonts/`.

Campos seguem um único padrão: use `campo-form` ou `campo-pesquisa` e, em listas
longas, `data-busca` (ou `data-busca-multipla`) no `<select>`. Novas telas incluem
`{% include "_head.html" %}` e referenciam arquivos com `estatico('nome')`. Páginas
logadas definem `menu_titulo` e, se fizerem parte do menu, `menu_ativo`, e incluem
`{% include "_menu.html" %}`; os links de navegação ficam somente nesse arquivo.

Após alterar classes HTML ou estilos, gere novamente o arquivo compilado:

```powershell
npm ci
npm run build:css
```

Mantenha `static/tailwind.css` no Git junto com as alterações para que o Render
possa servi-lo sem precisar instalar Node durante a publicação Python.

### SQLite em produção

O TrackIT usa SQLite. O arquivo `custodia.db` fica ignorado pelo Git para que
uma cópia antiga não seja publicada junto com o código. Em hospedagens cujo
disco local é temporário, configure um disco persistente e defina
`CUSTODIA_DB_PATH` como o caminho do arquivo dentro do ponto de montagem. No
Render, por exemplo, use `/var/data/custodia.db` e monte o disco em `/var/data`.
Sem disco persistente, o serviço ainda inicia com SQLite, mas os dados locais
podem ser perdidos ao reiniciar, suspender ou publicar uma versão.

Antes de publicar a remoção do arquivo SQLite do Git, baixe o backup da
instalação ativa em **Administração → Backup e restauração** e guarde-o fora da
hospedagem. Depois de configurar o disco, restaure esse arquivo pela mesma tela.

No desenvolvimento, o aplicativo gera e reutiliza uma chave local em
`.custodia_dev_secret` e usa `http://192.168.100.16:8000` para os QR codes por
padrão, preservando o endereço usado pelas etiquetas deste ambiente. Esse
arquivo é ignorado pelo Git. Se o IP do computador mudar, defina
`CUSTODIA_PUBLIC_BASE_URL` com o endereço atual. O celular precisa estar na
mesma rede e o firewall deve permitir conexões na porta 8000. Ao reiniciar, o
aplicativo atualiza as imagens QR salvas com o endereço configurado; etiquetas
já impressas precisam ser impressas novamente.

Em produção, defina `CUSTODIA_ENV=production`, `CUSTODIA_SECRET_KEY` com pelo
menos 32 caracteres aleatórios e `CUSTODIA_PUBLIC_BASE_URL` com a URL HTTPS
pública acessível pelos celulares (sem barra final). Não reutilize a chave de
desenvolvimento nem a inclua no repositório.

## Rastreabilidade e relatórios

Na página administrativa de relatórios, é possível baixar os equipamentos em
CSV ou Excel; a exportação respeita os filtros de situação, unidades, setores,
responsáveis e busca. A página
`/admin/auditoria` registra cadastros, edições, ativações, inativações, exclusões e decisões
de transferência, sempre sem armazenar PINs ou senhas nos eventos. O detalhe de
cada equipamento mostra origem e destino das movimentações concluídas. Para
movimentações antigas, a origem inicial pode aparecer como não registrada se
ela não puder ser inferida dos registros disponíveis.

Na página `/admin/backup`, um administrador pode baixar uma cópia SQLite ou
restaurar um arquivo `.db`, `.sqlite` ou `.sqlite3` de até 100 MB. A restauração
valida a integridade do arquivo, salva automaticamente os dados atuais em
`backups` e encerra a sessão para exigir novo login. Backups antigos em
`.trackit_backups` continuam disponíveis pela tela. Proteja essas pastas com os
mesmos cuidados do banco principal; elas contêm dados e credenciais protegidos
por hash.

Na área pessoal, transferências recebidas são atualizadas automaticamente a
cada 45 segundos enquanto a página está visível.

Alterações feitas por navegador precisam enviar `Origin` ou `Referer` da mesma
origem, para a proteção contra requisições forjadas. Clientes de API também
devem enviar um desses cabeçalhos com a origem da aplicação.

Após atualizar uma instalação antiga, os administradores precisam definir uma
senha administrativa exclusiva na tela de administração antes de entrar no
painel. Para contas antigas sem senha administrativa, configure a primeira
senha localmente com `python configurar_senha_admin.py`; o comando aceita
somente administradores ativos que ainda não tenham senha definida. O PIN
continua funcionando somente para o acesso pessoal.

## PIN de acesso

Novos PINs têm 6 números e não podem ser repetidos nem sequenciais. O login usa
somente o PIN e limita os erros por IP: 10 em 15 minutos e 40 em 24 horas. Um PIN
definido pelo administrador é provisório, e a pessoa precisa trocá-lo no primeiro
acesso por PIN. O login ainda aceita 4 números para as contas anteriores; a tela
de gerenciamento marca quem falta migrar. Quando ninguém mais estiver marcado,
retire os 4 números do padrão usado em `/login`.

## Testes

Instale também as dependências de teste e rode a suíte com:

```powershell
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

Os testes da aplicação usam um banco e cópias dos arquivos estáticos em uma
pasta temporária; não alteram `custodia.db`.

## Padrão de código

O Python segue as regras de `ruff.toml`. O Ruff roda só em desenvolvimento, sem
entrar em `requirements.txt` nem na imagem Docker. Com o `uv` instalado, verifique
e formate o código antes de enviar alterações:

```powershell
uvx ruff@0.17.4 check --fix .
uvx ruff@0.17.4 format .
```
