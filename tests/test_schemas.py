"""Testes unitários das regras que validam corpos JSON da API."""

import unittest

from pydantic import ValidationError

import schemas


class EquipamentoEditarTests(unittest.TestCase):
    """Protege limite e normalização do nome usado na edição de ativos."""

    def test_rejeita_nome_vazio(self):
        """A API deve rejeitar campo omitido ou string vazia antes de gravar."""
        with self.assertRaises(ValidationError):
            schemas.EquipamentoEditar(nome="")

    def test_rejeita_nome_somente_com_espacos(self):
        """Espaços não podem contornar a regra de nome obrigatório."""
        with self.assertRaises(ValidationError):
            schemas.EquipamentoEditar(nome="   ")

    def test_remove_espacos_externos_e_preserva_nome_valido(self):
        """Normalizar bordas evita salvar nomes com espaços acidentais."""
        dados = schemas.EquipamentoEditar(nome="  Notebook  ")
        self.assertEqual(dados.nome, "Notebook")

    def test_rejeita_nome_acima_do_limite(self):
        """O tamanho máximo do esquema protege banco e telas que exibem o valor."""
        with self.assertRaises(ValidationError):
            schemas.EquipamentoEditar(nome="n" * 201)


class PinTests(unittest.TestCase):
    """PINs novos aceitam exclusivamente seis algarismos decimais."""

    def test_usuario_aceita_pin_de_seis_digitos(self):
        dados = schemas.UsuarioCriar(nome="Ana", username="ana", pin="012395", local_id=1)
        self.assertEqual(dados.pin, "012395")

    def test_usuario_rejeita_pin_com_tamanho_ou_caracteres_invalidos(self):
        for pin in ("1234", "12345", "1234567", "12a456", "12-456", "１２３４５６"):
            with self.subTest(pin=pin), self.assertRaises(ValidationError):
                schemas.UsuarioCriar(nome="Ana", username="ana", pin=pin, local_id=1)

    def test_edicao_rejeita_pin_com_tamanho_ou_caracteres_invalidos(self):
        for pin in ("1234", "12345", "1234567", "12a456", "12-456", "１２３４５６"):
            with self.subTest(pin=pin), self.assertRaises(ValidationError):
                schemas.UsuarioAdminEditar(nome="Ana", username="ana", local_id=1, pin=pin)


if __name__ == "__main__":
    unittest.main()
