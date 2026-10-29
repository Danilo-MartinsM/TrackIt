# custodia_de_equipamentos

## Configuração para execução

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

Alterações feitas por navegador precisam enviar `Origin` ou `Referer` da mesma
origem, para a proteção contra requisições forjadas. Clientes de API também
devem enviar um desses cabeçalhos com a origem da aplicação.

