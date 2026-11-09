"""Rotas relacionadas a relatorios."""

import csv
import io
import json
from datetime import datetime
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

import models
from trackit.database import get_db
from trackit.security import (
    conta_admin_ativa,
    exigir_admin,
    url_login_admin,
    usuario_admin_ativo,
)
from trackit.services import (
    carregar_relacoes_equipamento,
    consultar_equipamentos,
    normalizar_ids_filtro,
)
from trackit.templates import templates

router = APIRouter()


def _carregar_para_exportacao(consulta):
    """Inclui o histórico, de onde as planilhas tiram a última movimentação."""
    return carregar_relacoes_equipamento(consulta).options(
        selectinload(models.Equipamento.movimentacoes)
    )


@router.get("/admin/relatorios")
def tela_relatorios_admin(
    request: Request,
    busca: str | None = None,
    filtro_local: list[str] | None = Query(default=None),
    filtro_usuario: list[str] | None = Query(default=None),
    filtro_setor: list[str] | None = Query(default=None),
    status_equipamento: str = "ativos",
    tamanho_pagina: int = 0,
    pagina: int = 1,
    db: Session = Depends(get_db),
):
    """Exibe o inventário filtrável e oferece paginação opcional para leitura."""
    exigir_admin(request, db)
    locais_selecionados = normalizar_ids_filtro(filtro_local)
    usuarios_selecionados = normalizar_ids_filtro(filtro_usuario)
    setores_selecionados = normalizar_ids_filtro(filtro_setor)
    consulta = carregar_relacoes_equipamento(
        consultar_equipamentos(
            db,
            busca,
            locais_selecionados,
            usuarios_selecionados,
            setores_selecionados,
            status_equipamento,
        )
    ).order_by(models.Equipamento.nome)
    total = consulta.count()
    tamanho_pagina = tamanho_pagina if tamanho_pagina in {0, 25, 50, 100} else 0
    total_paginas = max(1, (total + tamanho_pagina - 1) // tamanho_pagina) if tamanho_pagina else 1
    pagina = max(1, min(pagina, total_paginas))
    linhas = (
        consulta.offset((pagina - 1) * tamanho_pagina).limit(tamanho_pagina).all()
        if tamanho_pagina
        else consulta.all()
    )
    return templates.TemplateResponse(
        request=request,
        name="admin_relatorios.html",
        context={
            "equipamentos": linhas,
            "total": total,
            "locais": db.query(models.Local).order_by(models.Local.nome).all(),
            "usuarios": db.query(models.Usuario)
            .filter(models.Usuario.ativo.is_(True))
            .order_by(models.Usuario.nome)
            .all(),
            "setores": db.query(models.Setor).order_by(models.Setor.nome).all(),
            "busca": busca or "",
            "filtro_local": locais_selecionados,
            "filtro_usuario": usuarios_selecionados,
            "filtro_setor": setores_selecionados,
            "status_equipamento": status_equipamento,
            "tamanho_pagina": tamanho_pagina,
            "pagina": pagina,
            "total_paginas": total_paginas,
            "inicio": (pagina - 1) * tamanho_pagina + 1 if total else 0,
            "fim": min(pagina * tamanho_pagina, total) if tamanho_pagina else total,
            "filtros_query": urlencode(
                [
                    ("busca", busca or ""),
                    ("status_equipamento", status_equipamento),
                    ("tamanho_pagina", tamanho_pagina),
                    *[("filtro_local", item) for item in locais_selecionados],
                    *[("filtro_usuario", item) for item in usuarios_selecionados],
                    *[("filtro_setor", item) for item in setores_selecionados],
                ]
            ),
        },
    )


@router.get("/admin/qrcodes")
def tela_qrcodes_admin(
    request: Request,
    busca: str | None = None,
    status_equipamento: str = "ativos",
    db: Session = Depends(get_db),
):
    """Lista etiquetas disponíveis para montar uma seleção de impressão persistente."""
    exigir_admin(request, db)
    consulta = db.query(models.Equipamento)
    if status_equipamento == "ativos":
        consulta = consulta.filter(models.Equipamento.ativo.is_(True))
    elif status_equipamento == "inativos":
        consulta = consulta.filter(models.Equipamento.ativo.is_(False))
    if busca and busca.strip():
        termo = busca.strip()
        consulta = consulta.filter(
            or_(
                models.Equipamento.nome.contains(termo),
                models.Equipamento.patrimonio.contains(termo),
                models.Equipamento.numero_serie.contains(termo),
                models.Equipamento.id.contains(termo),
            )
        )
    return templates.TemplateResponse(
        request=request,
        name="admin_qrcodes.html",
        context={
            "equipamentos": consulta.order_by(models.Equipamento.nome).all(),
            "busca": busca or "",
            "status_equipamento": status_equipamento,
        },
    )


@router.get("/admin/relatorios/equipamentos.csv")
def exportar_relatorio_equipamentos(
    request: Request,
    busca: str | None = None,
    filtro_local: list[str] | None = Query(default=None),
    filtro_usuario: list[str] | None = Query(default=None),
    filtro_setor: list[str] | None = Query(default=None),
    status_equipamento: str = "ativos",
    busca_lista: str | None = None,
    db: Session = Depends(get_db),
):
    """Exporta o inventário filtrado como CSV compatível com planilhas.

    Os filtros de inventário reduzem o conjunto; busca_lista reproduz a busca
    local da tabela. Cada célula é protegida contra execução como fórmula.
    """
    exigir_admin(request, db)
    equipamentos = consultar_equipamentos(
        db, busca, filtro_local, filtro_usuario, filtro_setor, status_equipamento
    )
    if busca_lista and busca_lista.strip():
        termo_lista = busca_lista.strip()
        equipamentos = equipamentos.filter(
            or_(
                models.Equipamento.nome.contains(termo_lista),
                models.Equipamento.patrimonio.contains(termo_lista),
                models.Equipamento.numero_serie.contains(termo_lista),
                models.Equipamento.local.has(models.Local.nome.contains(termo_lista)),
                models.Equipamento.responsavel.has(models.Usuario.nome.contains(termo_lista)),
                models.Equipamento.setor.has(models.Setor.nome.contains(termo_lista)),
                models.Equipamento.recebedor_externo.contains(termo_lista),
                models.Equipamento.transferencia_pendente.has(
                    or_(
                        models.TransferenciaPendente.entregador.has(
                            models.Usuario.nome.contains(termo_lista)
                        ),
                        models.TransferenciaPendente.recebedor.has(
                            models.Usuario.nome.contains(termo_lista)
                        ),
                    )
                ),
            )
        )
    equipamentos = _carregar_para_exportacao(equipamentos).order_by(models.Equipamento.nome).all()

    def proteger_formula_planilha(valor) -> str:
        """Prefixa com apóstrofo texto que planilhas poderiam avaliar como fórmula."""
        texto = "" if valor is None else str(valor)
        if texto.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + texto
        return texto

    # newline vazio evita linhas extras no Windows; o BOM UTF-8 ajuda planilhas
    # comuns a reconhecer os acentos dos dados em português.
    arquivo = io.StringIO(newline="")
    escritor = csv.writer(arquivo)
    escritor.writerow(
        [
            "Nome",
            "Patrimônio",
            "Número de série",
            "Situação",
            "Unidade",
            "Setor",
            "Responsável",
            "Recebedor externo",
            "Transferência",
            "Última movimentação",
            "Observações",
            "Identificador",
        ]
    )
    for equipamento in equipamentos:
        pedido = equipamento.transferencia_pendente
        estado_transferencia = (
            f"Pendente: {pedido.entregador.nome} → {pedido.recebedor.nome}"
            if pedido
            else "Sem pendência"
        )
        escritor.writerow(
            proteger_formula_planilha(valor)
            for valor in (
                equipamento.nome,
                equipamento.patrimonio,
                equipamento.numero_serie,
                "Ativo" if equipamento.ativo else "Inativo",
                equipamento.local.nome if equipamento.local else None,
                equipamento.setor.nome if equipamento.setor else None,
                equipamento.responsavel.nome
                if equipamento.responsavel
                else equipamento.recebedor_externo,
                equipamento.recebedor_externo,
                estado_transferencia,
                equipamento.data_ultima_movimentacao,
                equipamento.observacao,
                equipamento.id,
            )
        )

    nome_arquivo = f"trackit_equipamentos_{datetime.now():%Y%m%d}.csv"
    return Response(
        content="\ufeff" + arquivo.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nome_arquivo}"'},
    )


@router.get("/admin/relatorios/equipamentos.xlsx")
def exportar_excel_equipamentos(
    request: Request,
    busca: str | None = None,
    filtro_local: list[str] | None = Query(default=None),
    filtro_usuario: list[str] | None = Query(default=None),
    filtro_setor: list[str] | None = Query(default=None),
    status_equipamento: str = "ativos",
    busca_lista: str | None = None,
    db: Session = Depends(get_db),
):
    """Gera planilha formatada com filtros, totais e dados do inventário."""
    exigir_admin(request, db)
    consulta = consultar_equipamentos(
        db, busca, filtro_local, filtro_usuario, filtro_setor, status_equipamento
    )
    if busca_lista and busca_lista.strip():
        termo_lista = busca_lista.strip()
        consulta = consulta.filter(
            or_(
                models.Equipamento.nome.contains(termo_lista),
                models.Equipamento.patrimonio.contains(termo_lista),
                models.Equipamento.numero_serie.contains(termo_lista),
                models.Equipamento.local.has(models.Local.nome.contains(termo_lista)),
                models.Equipamento.responsavel.has(models.Usuario.nome.contains(termo_lista)),
                models.Equipamento.setor.has(models.Setor.nome.contains(termo_lista)),
                models.Equipamento.recebedor_externo.contains(termo_lista),
                models.Equipamento.transferencia_pendente.has(
                    or_(
                        models.TransferenciaPendente.entregador.has(
                            models.Usuario.nome.contains(termo_lista)
                        ),
                        models.TransferenciaPendente.recebedor.has(
                            models.Usuario.nome.contains(termo_lista)
                        ),
                    )
                ),
            )
        )
    equipamentos = _carregar_para_exportacao(consulta).order_by(models.Equipamento.nome).all()

    import xlsxwriter

    # Gerar o Workbook em memória evita deixar arquivos temporários no servidor.
    planilha = io.BytesIO()
    pasta = xlsxwriter.Workbook(planilha, {"in_memory": True})
    folha = pasta.add_worksheet("Inventário")
    folha.set_tab_color("#376DA8")
    folha.hide_gridlines(2)
    folha.set_zoom(85)
    folha.freeze_panes(5, 0)

    # Formatos de célula compartilhados garantem aparência consistente; as
    # variantes pares/ímpares facilitam acompanhar cada linha da tabela.
    azul = "#376DA8"
    titulo = pasta.add_format(
        {
            "bold": True,
            "font_size": 18,
            "font_color": "#FFFFFF",
            "bg_color": "#26384A",
            "valign": "vcenter",
        }
    )
    subtitulo = pasta.add_format(
        {"font_size": 10, "font_color": "#596579", "bg_color": "#F5F7FA", "valign": "vcenter"}
    )
    resumo = pasta.add_format(
        {
            "bold": True,
            "font_size": 10,
            "font_color": "#26384A",
            "bg_color": "#EAF1F9",
            "valign": "vcenter",
        }
    )
    cabecalho = pasta.add_format(
        {
            "bold": True,
            "font_color": "#FFFFFF",
            "bg_color": azul,
            "bottom": 1,
            "bottom_color": "#2D5C91",
            "valign": "vcenter",
            "text_wrap": True,
        }
    )
    celula_par = pasta.add_format(
        {
            "font_color": "#26384A",
            "bg_color": "#FFFFFF",
            "bottom": 1,
            "bottom_color": "#E1E6ED",
            "valign": "top",
        }
    )
    celula_impar = pasta.add_format(
        {
            "font_color": "#26384A",
            "bg_color": "#F5F7FA",
            "bottom": 1,
            "bottom_color": "#E1E6ED",
            "valign": "top",
        }
    )
    celula_par_quebra = pasta.add_format(
        {
            "font_color": "#26384A",
            "bg_color": "#FFFFFF",
            "bottom": 1,
            "bottom_color": "#E1E6ED",
            "valign": "top",
            "text_wrap": True,
        }
    )
    celula_impar_quebra = pasta.add_format(
        {
            "font_color": "#26384A",
            "bg_color": "#F5F7FA",
            "bottom": 1,
            "bottom_color": "#E1E6ED",
            "valign": "top",
            "text_wrap": True,
        }
    )
    status_ativo = pasta.add_format(
        {"font_color": "#245A79", "bg_color": "#EAF1F9", "bold": True, "valign": "top"}
    )
    status_inativo = pasta.add_format(
        {"font_color": "#596579", "bg_color": "#EEF1F5", "bold": True, "valign": "top"}
    )

    # Títulos, larguras e valores abaixo usam a mesma ordem de colunas; mantenha
    # essas listas alinhadas ao adicionar ou remover um campo do relatório.
    colunas = [
        "Equipamento",
        "Patrimônio",
        "Número de série",
        "Situação",
        "Unidade",
        "Setor",
        "Responsável",
        "Recebedor externo",
        "Transferência",
        "Última movimentação",
        "Observações",
        "Identificador",
    ]
    larguras = [30, 18, 21, 14, 25, 22, 27, 25, 39, 23, 42, 38]
    # As primeiras linhas resumem filtros e totais; os cabeçalhos começam na
    # linha 5, que também permanece visível com freeze_panes durante a rolagem.
    folha.merge_range(0, 0, 0, len(colunas) - 1, "TrackIT  |  Inventário de equipamentos", titulo)
    folha.set_row(0, 36)
    situacoes = {"ativos": "Ativos", "inativos": "Inativos", "todos": "Todos"}
    filtros = [f"Situação: {situacoes[status_equipamento]}"]
    ids_locais = normalizar_ids_filtro(filtro_local)
    ids_setores = normalizar_ids_filtro(filtro_setor)
    ids_usuarios = normalizar_ids_filtro(filtro_usuario)
    if ids_locais:
        nomes = (
            db.query(models.Local.nome)
            .filter(models.Local.id.in_([int(item) for item in ids_locais]))
            .order_by(models.Local.nome)
            .all()
        )
        filtros.append("Unidades: " + ", ".join(nome for (nome,) in nomes))
    if ids_setores:
        nomes = (
            db.query(models.Setor.nome)
            .filter(models.Setor.id.in_([int(item) for item in ids_setores]))
            .order_by(models.Setor.nome)
            .all()
        )
        filtros.append("Setores: " + ", ".join(nome for (nome,) in nomes))
    if ids_usuarios:
        nomes = (
            db.query(models.Usuario.nome)
            .filter(models.Usuario.id.in_([int(item) for item in ids_usuarios]))
            .order_by(models.Usuario.nome)
            .all()
        )
        filtros.append("Responsáveis: " + ", ".join(nome for (nome,) in nomes))
    filtros.extend(
        f"Busca: {termo.strip()}" for termo in (busca, busca_lista) if termo and termo.strip()
    )
    folha.merge_range(
        1,
        0,
        1,
        len(colunas) - 1,
        f"Gerado em {datetime.now():%d/%m/%Y às %H:%M}  ·  " + "  |  ".join(filtros),
        subtitulo,
    )
    ativos = sum(1 for equipamento in equipamentos if equipamento.ativo)
    inativos = len(equipamentos) - ativos
    folha.merge_range(
        2,
        0,
        2,
        len(colunas) - 1,
        f"{len(equipamentos)} equipamento(s)  ·  {ativos} ativo(s)  ·  {inativos} inativo(s)",
        resumo,
    )
    folha.set_row(1, 24)
    folha.set_row(2, 25)

    linha_cabecalho = 4
    folha.write_row(linha_cabecalho, 0, colunas, cabecalho)
    folha.set_row(linha_cabecalho, 32)
    for indice, largura in enumerate(larguras):
        folha.set_column(indice, indice, largura)

    # Escreva todas as células como texto para que dados cadastrados nunca sejam
    # interpretados como fórmulas ao abrir a planilha.
    for deslocamento, equipamento in enumerate(equipamentos, start=1):
        linha = linha_cabecalho + deslocamento
        par = deslocamento % 2 == 1
        padrao = celula_par if par else celula_impar
        quebra = celula_par_quebra if par else celula_impar_quebra
        pedido = equipamento.transferencia_pendente
        valores = (
            equipamento.nome,
            equipamento.patrimonio or "",
            equipamento.numero_serie or "",
            "Ativo" if equipamento.ativo else "Inativo",
            equipamento.local.nome if equipamento.local else "",
            equipamento.setor.nome if equipamento.setor else "",
            equipamento.responsavel.nome
            if equipamento.responsavel
            else equipamento.recebedor_externo or "",
            equipamento.recebedor_externo or "",
            f"Pendente: {pedido.entregador.nome} → {pedido.recebedor.nome}"
            if pedido
            else "Sem pendência",
            equipamento.data_ultima_movimentacao,
            equipamento.observacao or "",
            equipamento.id,
        )
        for coluna, valor in enumerate(valores):
            formato = (
                status_ativo
                if coluna == 3 and equipamento.ativo
                else status_inativo
                if coluna == 3
                else quebra
                if coluna in {8, 10}
                else padrao
            )
            folha.write_string(linha, coluna, str(valor), formato)
        folha.set_row(linha, 32)

    ultima_linha = linha_cabecalho + max(1, len(equipamentos))
    folha.autofilter(linha_cabecalho, 0, ultima_linha, len(colunas) - 1)
    folha.set_landscape()
    folha.fit_to_pages(1, 0)
    folha.set_margins(0.25, 0.25, 0.5, 0.5)
    folha.set_header("&LTrackIT&RInventário de equipamentos")
    folha.set_footer("&LPágina &P de &N&RGerado pelo TrackIT")
    # O Workbook precisa ser fechado para finalizar o conteúdo do buffer antes
    # de enviar a resposta ao navegador.
    pasta.close()

    nome_arquivo = f"trackit_inventario_{datetime.now():%Y%m%d}.xlsx"
    return Response(
        content=planilha.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nome_arquivo}"'},
    )


@router.get("/admin/auditoria")
def tela_auditoria_admin(
    request: Request,
    busca: str | None = None,
    pagina: int = 1,
    db: Session = Depends(get_db),
):
    """Mostra eventos administrativos e movimentações recentes com busca e páginas."""
    if not request.session.get("usuario_id"):
        return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
    if not usuario_admin_ativo(request, db):
        if conta_admin_ativa(request, db):
            return RedirectResponse(url=url_login_admin(request.url.path), status_code=303)
        return RedirectResponse(url="/minha-area", status_code=303)
    if pagina < 1:
        pagina = 1

    consulta = db.query(models.RegistroAuditoria)
    if busca and busca.strip():
        termo = busca.strip()
        consulta = consulta.filter(
            or_(
                models.RegistroAuditoria.acao.contains(termo),
                models.RegistroAuditoria.entidade.contains(termo),
                models.RegistroAuditoria.entidade_id.contains(termo),
                models.RegistroAuditoria.detalhes.contains(termo),
                models.RegistroAuditoria.usuario.has(models.Usuario.nome.contains(termo)),
            )
        )
    total = consulta.count()
    por_pagina = 25
    total_paginas = max(1, (total + por_pagina - 1) // por_pagina)
    pagina = min(pagina, total_paginas)
    registros = (
        consulta.order_by(models.RegistroAuditoria.id.desc())
        .offset((pagina - 1) * por_pagina)
        .limit(por_pagina)
        .all()
    )
    eventos = []
    for registro in registros:
        try:
            resumo = json.loads(registro.detalhes).get("resumo", registro.detalhes)
        except (TypeError, json.JSONDecodeError):
            resumo = registro.detalhes
        eventos.append(
            {
                "data_hora": registro.data_hora,
                "usuario": registro.usuario.nome if registro.usuario else "Conta indisponível",
                "acao": registro.acao,
                "entidade": registro.entidade,
                "entidade_id": registro.entidade_id,
                "resumo": resumo,
            }
        )

    return templates.TemplateResponse(
        request=request,
        name="admin_auditoria.html",
        context={
            "eventos": eventos,
            "busca": busca or "",
            "pagina": pagina,
            "total_paginas": total_paginas,
            "total_registros": total,
            "nome_usuario": request.session.get("usuario_nome"),
        },
    )
