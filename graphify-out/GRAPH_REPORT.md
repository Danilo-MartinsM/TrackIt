# Graph Report - custodia_de_equipamentos  (2026-11-09)

## Corpus Check
- Corpus is ~32,746 words - fits in a single context window. You may not need a graph.

## Summary
- 768 nodes · 1414 edges · 52 communities (24 shown, 28 thin omitted)
- Extraction: 96% EXTRACTED · 4% INFERRED · 0% AMBIGUOUS · INFERRED: 54 edges (avg confidence: 0.89)
- Token cost: 882,470 input · 0 output

## Community Hubs (Navigation)
- HTTP Load Test Scripts
- Backup and Restore
- Deployment and Operations Docs
- Equipment Admin and Reports
- Docker Compose Services
- App Flow Tests: Security
- Page Routes and Access
- Backend Module Wiring
- App Factory and Error Handling
- Login and Rate-Limited Auth
- PIN and Password Security
- Catalog Status Management
- HTML Page Templates
- App Startup and Config
- CI Test Workflow
- ORM Models and Report Tests
- Pydantic Input Schemas
- Equipment Edit Validation
- Login Attempt Limiter
- Transfer Accept and Reject
- Frontend Build Dependencies
- Audit Log and Creation
- Icon Generation Script
- User PIN Schema Validation
- Agent Workflow Docs
- Searchable Select Widget
- Transfer Notifications UI
- Admin Profile Form Toggles
- QR Print Cart
- Playwright MCP Config
- Feedback UI Helpers
- Equipment Deactivation UI
- SQLite WAL Mode
- Docker Entrypoint
- Android Icon 192
- Android Icon 512
- Favicon 32
- Tab Selection Helpers
- Apple Touch Icon
- Favicon 16
- QR Code 1040fe5c
- QR Code 2ffbd91f
- QR Code 43c69526
- QR Code 782bf618
- QR Code dc4b65c4
- QR Code dc9f5921

## God Nodes (most connected - your core abstractions)
1. `FluxosDaAplicacaoTests` - 67 edges
2. `exigir_admin()` - 29 edges
3. `registrar_auditoria()` - 27 edges
4. `usuario_admin_ativo()` - 20 edges
5. `conta_admin_ativa()` - 17 edges
6. `usuario_ativo()` - 16 edges
7. `restaurar_backup()` - 14 edges
8. `criar_usuario()` - 13 edges
9. `atualizar_usuario_admin()` - 13 edges
10. `tela_dashboard()` - 13 edges

## Surprising Connections (you probably didn't know these)
- `FluxosDaAplicacaoTests` --uses--> `LimitadorTentativas`  [INFERRED]
  tests/test_app_flows.py → trackit/limite_tentativas.py
- `criar_aplicacao()` --indirect_call--> `aplicar_cabecalhos()`  [INFERRED]
  main.py → trackit/cabecalhos.py
- `criar_aplicacao()` --calls--> `gerar_qrcode_equipamento()`  [EXTRACTED]
  main.py → trackit/services.py
- `criar_local()` --calls--> `Local`  [EXTRACTED]
  trackit/routers/catalogos.py → models.py
- `criar_setor()` --calls--> `Setor`  [EXTRACTED]
  trackit/routers/catalogos.py → models.py

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **Oracle VM Runtime Stack** — operacao_vm_oracle_caddy_service, operacao_vm_oracle_trackit_service, operacao_vm_oracle_custodia_db, operacao_vm_oracle_docker_volumes, operacao_vm_oracle_env_file [EXTRACTED 1.00]
- **Production Environment Settings** — readme_custodia_db_path, readme_custodia_public_base_url, readme_custodia_secret_key [EXTRACTED 1.00]
- **Custody transfer request and acceptance flow** — templates_bipar_registrarmovimentacao, templates_minha_area_atualizarnotificacoes, templates_minha_area_respondertransferencia, templates_minha_area_aceite_de_transferencia [INFERRED 0.85]
- **Logical activation status controls** — templates_admin_gerenciar_alterarstatus, templates_detalhes_alterarstatusequipamento, templates_dashboard_reativarequipamento [INFERRED 0.85]

## Communities (52 total, 28 thin omitted)

### Community 0 - "HTTP Load Test Scripts"
Cohesion: 0.06
Nodes (27): main(), autenticar(), executar_conexao(), main(), Resultado, resumir(), abrir_conexao(), executar_sessao() (+19 more)

### Community 1 - "Backup and Restore"
Cohesion: 0.06
Nodes (15): main(), main(), limpar_ambiente_temporario(), baixar_backup(), baixar_backup_salvo(), caminho_banco_dados(), criar_backup_sqlite(), _instalar_backup() (+7 more)

### Community 2 - "Deployment and Operations Docs"
Cohesion: 0.06
Nodes (32): backup_sqlite.py Backup Command, Oracle VM Docker Deployment Guide, exportar_sqlite.py Consistent Snapshot, OCI Stateful Ingress Rules, trackit-data Persistent Volume, caddy Reverse Proxy Service, custodia.db SQLite Database, caddy_data, caddy_config and trackit_qrcodes Volumes (+24 more)

### Community 3 - "Equipment Admin and Reports"
Cohesion: 0.08
Nodes (13): alterar_status_equipamento(), atualizar_equipamento(), deletar_equipamento(), _pode_consultar(), tela_detalhes(), _carregar_para_exportacao(), exportar_excel_equipamentos(), exportar_relatorio_equipamentos() (+5 more)

### Community 4 - "Docker Compose Services"
Cohesion: 0.05
Nodes (36): depends_on, environment, image, ports, restart, security_opt, volumes, trackit (+28 more)

### Community 6 - "Page Routes and Access"
Cohesion: 0.11
Nodes (13): tela_administracao(), tela_cadastros_admin(), notificacoes_transferencias(), tela_bipar(), tela_dashboard(), tela_auditoria_admin(), conta_admin_ativa(), supervisor_ativo() (+5 more)

### Community 7 - "Backend Module Wiring"
Cohesion: 0.15
Nodes (3): get_db(), preparar_banco(), mensagem_bloqueio()

### Community 9 - "App Factory and Error Handling"
Cohesion: 0.10
Nodes (8): criar_aplicacao(), aplicar_cabecalhos(), _politica_cache(), _navegacao_html(), _pagina_erro(), registrar_tratadores_erro(), _tratar_erro_interno(), _tratar_http()

### Community 10 - "Login and Rate-Limited Auth"
Cohesion: 0.08
Nodes (7): endereco_cliente(), tela_login(), tela_login_ti(), validar_login(), sair(), tela_minha_area(), validar_login_ti()

### Community 12 - "PIN and Password Security"
Cohesion: 0.15
Nodes (9): atualizar_usuario_admin(), criar_usuario(), autenticar_pin(), gerar_hash(), gerar_impressao_pin(), validar_pin_disponivel(), validar_senha_admin(), verificar_senha() (+1 more)

### Community 13 - "Catalog Status Management"
Cohesion: 0.16
Nodes (9): AtivoAtualizar, _alterar_status_cadastro(), alterar_status_setor(), alterar_status_unidade(), alterar_status_usuario(), _atualizar_nome_cadastro(), atualizar_setor_admin(), atualizar_unidade_admin() (+1 more)

### Community 14 - "HTML Page Templates"
Cohesion: 0.18
Nodes (14): _head.html (shared head partial), admin_auditoria.html (audit log page), admin_backup.html (backup and restore page), admin_cadastros.html (registration page), admin_gerenciar.html (record management page), admin_qrcodes.html (QR code print page), admin_relatorios.html (inventory reports page), bipar.html (equipment transfer page) (+6 more)

### Community 16 - "CI Test Workflow"
Cohesion: 0.11
Nodes (18): jobs, testes, name, on, pull_request, push, permissions, contents (+10 more)

### Community 17 - "ORM Models and Report Tests"
Cohesion: 0.16
Nodes (4): Equipamento, Local, Setor, Usuario

### Community 18 - "Pydantic Input Schemas"
Cohesion: 0.15
Nodes (5): EquipamentoCriar, LocalCriar, MovimentacaoCriar, NomeCadastroEditar, SetorCriar

### Community 21 - "Transfer Accept and Reject"
Cohesion: 0.22
Nodes (5): HistoricoMovimentacao, TransferenciaPendente, aceitar_transferencia(), recusar_transferencia(), registrar_movimentacao()

### Community 22 - "Frontend Build Dependencies"
Cohesion: 0.21
Nodes (12): devDependencies, @fontsource-variable/inter@5.2.8, @fortawesome/fontawesome-free@6.7.2, tailwindcss@4.3.3, @tailwindcss/cli@4.3.3, scripts, build:css, watch:css (+4 more)

### Community 23 - "Audit Log and Creation"
Cohesion: 0.18
Nodes (4): RegistroAuditoria, criar_equipamento(), criar_local(), registrar_auditoria()

### Community 25 - "Icon Generation Script"
Cohesion: 0.22
Nodes (6): icones, NOMES_ANTIGOS, pastaSvg, raiz, regraDoIcone(), regras

### Community 26 - "User PIN Schema Validation"
Cohesion: 0.25
Nodes (3): UsuarioAdminEditar, UsuarioCriar, PinTests

### Community 27 - "Agent Workflow Docs"
Cohesion: 0.33
Nodes (7): Agent Skills Configuration, Architecture Decision Records (docs/adr), Domain Docs Conventions, GLOSSARY.md Vocabulary, Local Markdown Issue Tracker, Wayfinding Map and Child Tickets, Triage Labels

### Community 28 - "Searchable Select Widget"
Cohesion: 0.48
Nodes (6): aprimorarSelect(), abrir(), desenharEtiquetas(), fechar(), renderizar(), selecionar()

### Community 29 - "Transfer Notifications UI"
Cohesion: 0.29
Nodes (3): registrarMovimentacao(), desenharTransferencias(), responderTransferencia()

### Community 33 - "Playwright MCP Config"
Cohesion: 0.50
Nodes (3): cmd, playwright, @playwright/mcp

## Knowledge Gaps
- **31 isolated node(s):** `cmd`, `@playwright/mcp`, `exportar_sqlite.py Consistent Snapshot`, `caddy_data, caddy_config and trackit_qrcodes Volumes`, `criar_aplicacao() Router Registration` (+26 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 360 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **28 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `FluxosDaAplicacaoTests` connect `App Flow Tests: Security` to `Backup and Restore`, `App Flow Tests: Transfers`, `App Flow Tests: Admin Accounts`, `ORM Models and Report Tests`, `Login Attempt Limiter`, `Read-Only Details Tests`, `Query Count Tests`?**
  _High betweenness centrality (0.187) - this node is a cross-community bridge._
- **What connects `cmd`, `@playwright/mcp`, `exportar_sqlite.py Consistent Snapshot` to the rest of the system?**
  _31 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `HTTP Load Test Scripts` be split into smaller, more focused modules?**
  _Cohesion score 0.06189640035118525 - nodes in this community are weakly interconnected._
- **Why does `exigir_admin()` connect `Equipment Admin and Reports` to `Backup and Restore`, `Page Routes and Access`, `Backend Module Wiring`, `PIN and Password Security`, `Catalog Status Management`, `App Startup and Config`, `Audit Log and Creation`?**
  _High betweenness centrality (0.035) - this node is a cross-community bridge._
- **Should `Backup and Restore` be split into smaller, more focused modules?**
  _Cohesion score 0.05587808417997097 - nodes in this community are weakly interconnected._
- **Why does `registrar_auditoria()` connect `Audit Log and Creation` to `HTTP Load Test Scripts`, `Backup and Restore`, `Equipment Admin and Reports`, `Backend Module Wiring`, `PIN and Password Security`, `Catalog Status Management`, `App Startup and Config`, `Transfer Accept and Reject`?**
  _High betweenness centrality (0.033) - this node is a cross-community bridge._
- **Should `Deployment and Operations Docs` be split into smaller, more focused modules?**
  _Cohesion score 0.06219512195121951 - nodes in this community are weakly interconnected._