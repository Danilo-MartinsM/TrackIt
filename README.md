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

### Banco persistente em hospedagem

O SQLite `custodia.db` é o padrão apenas para desenvolvimento local. Não
versione esse arquivo: ambientes como Render descartam arquivos locais ao
reiniciar, suspender ou publicar uma versão. O projeto ignora o arquivo no Git
e, com `CUSTODIA_ENV=production`, impede iniciar usando SQLite implícito quando
`DATABASE_URL` não estiver configurada. Isso evita que uma publicação pareça
funcionar enquanto grava em um banco temporário vazio.

O TrackIT aceita `DATABASE_URL` de PostgreSQL ou MySQL. Configure no serviço da
hospedagem a URL privada/interna do banco sempre que disponível. PostgreSQL é a
opção gerenciada oferecida pelo Render; bancos gratuitos têm prazo e limites,
portanto não servem como armazenamento permanente sem conferir as regras atuais
do plano. MySQL exige um provedor compatível e uma URL no formato
`mysql://usuario:senha@host:3306/banco`.

Para mover os cadastros existentes com segurança:

1. Antes de publicar qualquer versão que deixe de usar o SQLite, entre na
   instalação que contém os dados atuais e baixe um backup em **Administração →
   Backup e restauração**. Guarde o arquivo fora do serviço de hospedagem.
2. Crie uma base PostgreSQL ou MySQL vazia e instale as dependências do projeto.
3. Defina `DATABASE_URL` no terminal local apontando para essa base vazia e rode
   `python migrar_sqlite_para_banco.py caminho\para\backup.db`. O comando mostra
   quantos registros copiou por tabela e recusa bases de destino que já tenham
   dados.
4. Compare os totais e faça um teste local com a mesma `DATABASE_URL`. Só então
   configure a URL no serviço web e publique a versão.
5. Baixe outro backup após a mudança e mantenha uma cópia independente da
   hospedagem.

Não configure a hospedagem para o banco novo antes de copiar os dados: um banco
vazio faria o TrackIT iniciar sem os cadastros anteriores. A tela de backup
integrada continua funcionando para SQLite; para PostgreSQL/MySQL, use os
backups do provedor.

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
`/admin/auditoria` registra cadastros, edições, ativações, inativações e decisões
de transferência, sempre sem armazenar PINs ou senhas nos eventos. O detalhe de
cada equipamento mostra origem e destino das movimentações concluídas. Para
movimentações antigas, a origem inicial pode aparecer como não registrada se
ela não puder ser inferida dos registros disponíveis.

Na página `/admin/backup`, um administrador pode baixar uma cópia SQLite ou
restaurar um arquivo `.db`, `.sqlite` ou `.sqlite3` de até 100 MB. A restauração
valida a integridade do arquivo, salva automaticamente os dados atuais em
`.trackit_backups` e encerra a sessão para exigir novo login. Proteja essa pasta
com os mesmos cuidados do banco principal; ela contém dados e credenciais
protegidos por hash.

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

## Testes

Instale também as dependências de teste e rode a suíte com:

```powershell
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

Os testes da aplicação usam um banco e cópias dos arquivos estáticos em uma
pasta temporária; não alteram `custodia.db`.

