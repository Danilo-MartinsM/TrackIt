# Publicar o TrackIT em uma VM Oracle com Docker

Este roteiro mantém o SQLite no disco da VM, serve o app com HTTPS por Caddy e
não publica a porta interna do FastAPI. O container também se recusa a iniciar
se o arquivo do banco não estiver montado, para evitar uma instalação vazia.

## 1. Preparar o código e proteger os dados

Faça commit e envie ao GitHub as alterações do Docker antes de clonar o projeto
na VM. O banco `custodia.db` não é enviado pelo Git.

No computador onde está o banco atual, gere um snapshot SQLite consistente:

```powershell
py -3 scripts\exportar_sqlite.py .\custodia.db .\trackit_oracle.db
```

Se o banco que deve ir para a VM é um backup baixado pelo painel do TrackIT,
use o caminho desse arquivo no lugar de `custodia.db`. Não apague o original.

## 2. Conectar à VM e conferir o sistema

No OCI Console, anote o IP público e a chave privada SSH escolhida ao criar a
instância. No PowerShell do Windows, conecte-se (substitua o IP e o caminho da
chave):

```powershell
ssh -i C:\caminho\para\chave-oci.key ubuntu@IP_PUBLICO
```

Já na VM, confira a distribuição e a arquitetura:

```bash
cat /etc/os-release
uname -m
```

Os passos abaixo correspondem à imagem **Ubuntu 24.04** selecionada para esta VM.

## 3. Instalar Docker Engine e Compose no Ubuntu

Execute na sessão SSH da VM:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
cat <<EOF | sudo tee /etc/apt/sources.list.d/docker.sources > /dev/null
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin git
sudo systemctl enable --now docker
sudo docker run hello-world
sudo docker compose version
```

Os comandos oficiais instalam o Docker Engine, Buildx e o plugin Compose.
Use `sudo docker ...` nas etapas seguintes; dar acesso ao grupo `docker` equivale
a conceder privilégios administrativos na VM.

## 4. Abrir somente o tráfego necessário na Oracle Cloud

Na VCN/sub-rede ou no Network Security Group associado à VM, adicione regras
de entrada **stateful**:

| Protocolo | Porta de destino | Origem |
|---|---:|---|
| TCP | 80 | `0.0.0.0/0` |
| TCP | 443 | `0.0.0.0/0` |
| UDP | 443 | `0.0.0.0/0` (opcional, HTTP/3) |
| TCP | 22 | Seu IP público `/32` |

Não abra a porta 8000: o FastAPI só estará acessível pelo Caddy dentro do
Docker. Para acesso público, a VM precisa de IP público, sub-rede pública e
rota de internet configurada na VCN.

## 5. Acessar pelo IP enquanto ainda não há domínio

Por enquanto, preencha `DOMAIN` com o IP público da VM. O Caddy servirá o IP em
HTTPS usando uma autoridade certificadora local. O navegador ou celular mostrará
um aviso de certificado até você confiar nessa autoridade; isso serve para
conferir a instalação, mas não é a configuração pública definitiva.

Quando tiver um domínio, crie um registro DNS `A` apontando para o IP da VM,
troque `DOMAIN` no `.env` pelo domínio e reinicie com `sudo docker compose up -d`.
O Caddy solicitará e renovará um certificado público automaticamente. O app
atualiza os QR codes digitais com a nova URL na inicialização; etiquetas físicas
impressas com o IP antigo precisam ser impressas novamente.

## 6. Baixar o projeto e preparar o volume SQLite

Na VM, clone o repositório e crie o diretório persistente:

```bash
cd ~
git clone https://github.com/Danilo-MartinsM/custodia_de_equipamentos.git
cd custodia_de_equipamentos
mkdir -p trackit-data
```

Em outro PowerShell no computador, envie o snapshot que foi criado na etapa 1:

```powershell
scp -i C:\caminho\para\chave-oci.key .\trackit_oracle.db ubuntu@IP_PUBLICO:/home/ubuntu/trackit_oracle.db
```

Volte ao SSH e transfira a cópia para o volume com as permissões do usuário do
container. No Ubuntu:

```bash
sudo install -o 10001 -g 10001 -m 600 /home/ubuntu/trackit_oracle.db trackit-data/custodia.db
sudo chown 10001:10001 trackit-data
sudo chmod 700 trackit-data
```


O app encerra a inicialização com uma mensagem clara se esse arquivo estiver
ausente; isso evita criar sem querer uma base vazia sem seus usuários.

## 7. Definir domínio e segredo

Na VM, crie o arquivo privado de configuração:

```bash
cp .env.example .env
openssl rand -hex 32
nano .env
```

No `.env`, substitua:

- `DOMAIN` pelo IP público da VM, até você configurar um domínio;
- `ACME_EMAIL` por um e-mail seu;
- `CUSTODIA_SECRET_KEY` pelo texto de 64 caracteres gerado pelo `openssl`.

Salve o arquivo e proteja-o:

```bash
chmod 600 .env
```

## 8. Construir e iniciar

Ainda na pasta do projeto:

```bash
sudo docker compose config --quiet
sudo docker compose up -d --build
sudo docker compose ps
sudo docker compose logs -f trackit caddy
```

Quando os dois serviços estiverem ativos, abra `https://IP_PUBLICO/login`.
Entre com as contas que já estavam no SQLite enviado.

Ao usar o IP, aceite o aviso de certificado apenas para esta etapa de
configuração. Para retirar o aviso em um dispositivo de teste, exporte a
autoridade local do Caddy e instale o certificado raiz no dispositivo:

```bash
sudo docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./caddy-local-root.crt
```

Depois de apontar um domínio próprio, os dispositivos recebem o certificado
público confiável e não precisam dessa autoridade local.

## 9. Backup e atualizações

Crie uma cópia consistente do SQLite a qualquer momento:

```bash
sudo docker compose exec -T trackit python /app/scripts/backup_sqlite.py
```

Os arquivos ficam em `trackit-data/backups/`, no volume persistente, e também
aparecem na lista da tela administrativa. Backups antigos em
`trackit-data/.trackit_backups/` continuam disponíveis na mesma tela. Baixe
cópias para outro local regularmente. Para atualizar o código, mantenha o
banco e o `.env` e execute:

```bash
git pull
sudo docker compose up -d --build
```

O volume `trackit-data` persiste o SQLite entre reinícios e reconstruções do
container. O volume Docker `caddy_data` preserva os certificados HTTPS.
cd ~/custodia_de_equipamentos
git pull --ff-only
sudo docker compose up -d --build
sudo docker compose ps
