import unittest

from pydantic import ValidationError

import schemas


class EquipamentoEditarTests(unittest.TestCase):
    def test_rejeita_nome_vazio(self):
        with self.assertRaises(ValidationError):
            schemas.EquipamentoEditar(nome="")

    def test_rejeita_nome_somente_com_espacos(self):
        with self.assertRaises(ValidationError):
            schemas.EquipamentoEditar(nome="   ")

    def test_remove_espacos_externos_e_preserva_nome_valido(self):
        dados = schemas.EquipamentoEditar(nome="  Notebook  ")
        self.assertEqual(dados.nome, "Notebook")

    def test_rejeita_nome_acima_do_limite(self):
        with self.assertRaises(ValidationError):
            schemas.EquipamentoEditar(nome="n" * 201)


if __name__ == "__main__":
    unittest.main()
