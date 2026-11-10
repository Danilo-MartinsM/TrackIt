# Operar o TrackIT na VM Oracle

Este guia reúne os comandos usuais para administrar a instalação do TrackIT.
Os comandos marcados como **Windows / PowerShell** são executados no seu
computador. Os marcados como **VM / Ubuntu** são executados depois de conectar
por SSH.

## Como o servidor está montado

| Parte | O que faz |
|---|---|
| Ubuntu Server 24.04 LTS | Sistema operacional da VM Oracle. |
| Docker Engine e Docker Compose | Mantêm e coordenam os containers da aplicação. |
| `trackit` | Aplicação Python com FastAPI e Uvicorn; usa SQLite e SQLAlchemy. A porta 8000 fica somente na rede interna do Docker. |
| `caddy` | Proxy reverso de entrada. Recebe HTTP/HTTPS nas portas 80 e 443, encaminha para o TrackIT e administra certificados HTTPS. |
| `trackit-data/custodia.db` | Banco SQLite persistente no disco da VM. Não faz parte do Git nem da imagem do container. |
| `trackit-data/backups/` | Backups criados pelo comando de backup. A tela administrativa também lista os backups permitidos pela aplicação. |
| volumes Docker `caddy_data`, `caddy_config` e `trackit_qrcodes` | Guardam certificados/configuração do Caddy e imagens QR geradas. |
| `.env` | Configura domínio, e-mail do certificado e segredo da sessão. Deve permanecer privado na VM. |

O projeto **não usa Apache nem Nginx**. O Caddy faz o papel de proxy reverso e
terminação HTTPS; o FastAPI/Uvicorn executa o sistema dentro de outro container.
O Caddy encaminha pedidos para `trackit:8000` na rede privada do Compose.

## 1. Conectar à VM

**Windows / PowerShell:**

```powershell
ssh -i C:\Users\danil\secret\ssh-key-2026-10-30.key ubuntu@136.248.117.29
```

Isso abre uma sessão de terminal na VM. Mantenha a chave `.key` privada. Para
encerrar a sessão SSH, digite `exit`.

**VM / Ubuntu:** entre na pasta do projeto antes de usar os comandos Compose:

```bash
cd ~/custodia_de_equipamentos
```

## 2. Ver informações da VM

```bash
cat /etc/os-release
uname -a
uname -m
nproc
free -h
df -h
uptime
```

- `cat /etc/os-release`: distribuição e versão do Ubuntu.
- `uname -a` e `uname -m`: kernel e arquitetura.
- `nproc`: número de CPUs disponíveis para o sistema.
- `free -h`: memória usada e livre.
- `df -h`: espaço usado e livre nos discos.
- `uptime`: há quanto tempo a VM está ligada e carga recente.

O nome do *shape* da VM, a quantidade de OCPUs configurada e os detalhes da
VNIC são exibidos no OCI Console, na página da instância.

## 3. Ver estado e logs do TrackIT

Rode estes comandos na pasta `~/custodia_de_equipamentos`:

```bash
sudo docker compose ps
sudo docker compose ps -a
sudo docker compose logs --tail=100
sudo docker compose logs --tail=100 trackit
sudo docker compose logs --tail=100 caddy
sudo docker compose logs -f trackit caddy
```

- `ps`: mostra os serviços em execução e as portas publicadas.
- `ps -a`: também mostra containers parados ou que encerraram com erro.
- `logs --tail=100`: mostra as últimas 100 linhas; troque o número conforme necessário.
- `logs -f`: acompanha os logs ao vivo. `Ctrl+C` para de acompanhar os logs, mas **não** para os serviços.
- `trackit`: use para erros da aplicação, login ou banco.
- `caddy`: use para acesso externo, proxy e certificado HTTPS.

Outros comandos para inspecionar recursos:

```bash
sudo docker compose top
sudo docker stats --no-stream
sudo docker system df
sudo systemctl status docker --no-pager
sudo journalctl -u docker -n 100 --no-pager
```

`docker stats` mostra consumo dos containers. `docker system df` mostra o espaço
usado por imagens, containers e volumes. `systemctl` e `journalctl` consultam
o serviço Docker do Ubuntu; o Caddy é um container, não um serviço Caddy do
Ubuntu.

## 4. Iniciar, parar e reiniciar

```bash
sudo docker compose up -d
sudo docker compose start
sudo docker compose stop
sudo docker compose restart trackit
sudo docker compose restart caddy
```

- `up -d`: cria ou inicia os serviços conforme a configuração atual e deixa o terminal livre.
- `start`: inicia containers existentes que foram parados.
- `stop`: para os containers sem removê-los.
- `restart trackit`: reinicia só a aplicação, sem reconstruir a imagem.
- `restart caddy`: reinicia só o proxy e HTTPS.

Depois de reiniciar, confirme com:

```bash
sudo docker compose ps
```

## 5. Atualizar o código publicado no GitHub

Primeiro, envie suas alterações do computador para o GitHub. Depois, na VM:

```bash
cd ~/custodia_de_equipamentos
git status --short
git pull --ff-only
sudo docker compose up -d --build
sudo docker compose ps
sudo docker compose logs --tail=50 trackit caddy
```

- `git status --short`: mostra alterações locais na VM antes de atualizar.
- `git pull --ff-only`: baixa uma atualização sem criar um merge automático.
- `up -d --build`: reconstrói a imagem do TrackIT com o código atualizado e inicia os serviços.

O `up -d --build` não reinicia o Caddy quando só o `Caddyfile` muda. Se a
atualização alterar esse arquivo, valide e reinicie o proxy:

```bash
sudo docker compose restart caddy
sudo docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
curl -sSI https://trackit-app.duckdns.org/login | grep -i strict-transport-security
```

Se o `git pull` avisar que há alterações locais, pare e confira `git status`;
não use `git reset --hard` para tentar resolver, pois isso descarta alterações.

## 6. Fazer e conferir um backup

O backup pelo painel de administração pode ser baixado para o computador. Pelo
terminal da VM, crie uma cópia consistente com:

```bash
cd ~/custodia_de_equipamentos
sudo docker compose exec -T trackit python /app/scripts/backup_sqlite.py
sudo docker compose exec -T trackit ls -lh /data/backups
```

O primeiro comando cria o backup no volume persistente. O segundo lista os
arquivos. A pasta de dados é protegida para o usuário interno do container;
por isso, use `sudo` ao inspecioná-la diretamente no host:

```bash
sudo ls -lh trackit-data
sudo ls -lh trackit-data/backups
```

Prefira baixar backups pelo painel do TrackIT e guardar uma cópia fora da VM.
Um backup guardado apenas no mesmo disco não protege contra perda da VM ou do
disco. Para restaurar, use **Administração → Backup e restauração**: o sistema
valida o arquivo e cria uma cópia dos dados atuais antes de trocar o banco.

### Cópia diária fora da VM

O script `scripts/backup_externo.sh` gera uma cópia validada, mantém as 7 cópias
diárias mais recentes em `trackit-data/backups/` e envia a nova para um bucket do
Oracle Object Storage. Backups feitos pelo painel não entram na limpeza.

**No OCI Console:**

1. Em **Storage → Buckets**, crie um bucket privado, por exemplo `trackit-backups`.
2. No bucket, crie um **Pre-Authenticated Request** do tipo *Bucket*, com acesso
   **Permit object writes** e validade longa. Copie a URL gerada: ela só aparece uma
   vez e termina em `/o/`. Anote a validade, pois o envio para quando ela expira.
3. Em **Lifecycle Policy Rules**, crie uma regra que apaga objetos após 30 dias. A
   Oracle exige uma política IAM permitindo ao serviço de Object Storage da região
   gerenciar objetos no compartimento; sem ela, a regra não é aplicada.

**VM / Ubuntu:** guarde o link, teste uma vez e agende a execução diária:

```bash
cd ~/custodia_de_equipamentos
nano .backup-externo.env    # BACKUP_PAR_URL="https://...termina-em/o/"
chmod 600 .backup-externo.env
sudo sh scripts/backup_externo.sh
echo '15 3 * * * root /bin/sh /home/ubuntu/custodia_de_equipamentos/scripts/backup_externo.sh >> /var/log/trackit-backup.log 2>&1' | sudo tee /etc/cron.d/trackit-backup
```

Confira no bucket se o arquivo chegou e acompanhe o resultado em
`/var/log/trackit-backup.log`. O link de envio equivale a uma senha de gravação:
não o publique. Para testar a recuperação, baixe uma cópia do bucket e use-a em
**Administração → Backup e restauração** de um ambiente de teste.

## 7. Conferir domínio e HTTPS

O domínio informado para acessar o TrackIT é `trackit-app.duckdns.org`. Confira
se ele aponta para o IP público atual da VM:

```bash
getent hosts trackit-app.duckdns.org
```

Veja a configuração do Caddy e seus logs:

```bash
sudo docker compose exec caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo docker compose logs --tail=100 caddy
```

Teste a página pública com uma requisição GET:

```bash
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' https://trackit-app.duckdns.org/login
```

Um resultado `HTTP 200` indica resposta normal da página de login. Erros de
certificado ou de emissão aparecem nos logs do Caddy. As regras da VCN ou do
Network Security Group da Oracle devem permitir **TCP 80 e 443** para a VM.
A porta **8000 não deve ser aberta ao público**.

Se alterar `DOMAIN` ou `ACME_EMAIL` no `.env`, valide e recrie os serviços para
que recebam as novas variáveis:

```bash
nano .env
sudo docker compose config --quiet
sudo docker compose up -d --force-recreate trackit caddy
sudo docker compose logs --tail=100 caddy
```

Não compartilhe nem publique o conteúdo do `.env`: ele contém o segredo usado
para assinar sessões.

## 8. Espaço em disco e atualizações do Ubuntu

```bash
df -h
sudo du -sh trackit-data
sudo docker system df
sudo apt update
apt list --upgradable
```

`apt update` atualiza a lista de pacotes disponíveis; não instala atualizações.
`apt list --upgradable` lista atualizações pendentes. Para instalar atualizações
do Ubuntu, use `sudo apt upgrade` em uma janela de manutenção. Se o Ubuntu
solicitar reinicialização, agende-a: o Docker está habilitado para iniciar com
o sistema e os containers usam `restart: unless-stopped`.

## Comandos para evitar em operação normal

- `sudo docker compose down`: remove containers e a rede do Compose e deixa o site fora do ar até ser iniciado novamente.
- `sudo docker compose down -v`: também remove volumes Docker, incluindo certificados/configuração do Caddy e QR codes gerados.
- `sudo docker system prune -a --volumes`: pode remover volumes que o Docker considera sem uso.
- `sudo rm -rf trackit-data`: apaga o SQLite e backups persistentes do TrackIT.
- Nunca substitua `trackit-data/custodia.db` enquanto a aplicação estiver rodando.
- Não copie só o `custodia.db` como backup: no modo WAL, parte dos dados recentes pode estar em `custodia.db-wal`. Use o script de backup ou a tela de backup.

Para a rotina comum, use `git pull --ff-only` seguido de
`sudo docker compose up -d --build`.

## Referências oficiais

- [Docker Compose: comandos](https://docs.docker.com/reference/cli/docker/compose/)
- [Caddy: HTTPS automático](https://caddyserver.com/docs/automatic-https)
- [Caddy: proxy reverso](https://caddyserver.com/docs/quick-starts/reverse-proxy)
