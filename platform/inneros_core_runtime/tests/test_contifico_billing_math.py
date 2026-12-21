import unittest
from unittest import mock

from inneros_core_runtime import contifico_billing as billing


class ContificoBillingMathTests(unittest.TestCase):
    def test_single_rate_totals_match_the_selected_rate(self):
        calc = billing._calc_iva_lines([
            {"cantidad": 2, "precio": 35, "porcentaje_iva": 15, "descripcion": "Servicio"}
        ])
        self.assertEqual(calc["subtotal"], 70.0)
        self.assertEqual(calc["iva"], 10.5)
        self.assertEqual(calc["total"], 80.5)
        self.assertEqual(calc["base_gravable"], 70.0)
        self.assertEqual(calc["base_cero"], 0.0)

    def test_mixed_tax_rates_sum_each_line_instead_of_forcing_fifteen_percent(self):
        calc = billing._calc_iva_lines([
            {"cantidad": 2, "precio": 100, "porcentaje_iva": 15},
            {"cantidad": 1, "precio": 50, "porcentaje_iva": 0},
            {"cantidad": 1, "precio": 80, "porcentaje_iva": 5},
        ])
        self.assertEqual(calc["subtotal"], 330.0)
        self.assertEqual(calc["iva"], 34.0)
        self.assertEqual(calc["total"], 364.0)
        self.assertEqual(calc["base_gravable"], 280.0)
        self.assertEqual(calc["base_cero"], 50.0)
        self.assertEqual(calc["subtotal_by_rate"], {"15": 200.0, "0": 50.0, "5": 80.0})

    def test_missing_or_invalid_tax_rate_fails_closed(self):
        for line in (
            {"cantidad": 1, "precio": 10},
            {"cantidad": 1, "precio": 10, "porcentaje_iva": None},
            {"cantidad": 1, "precio": 10, "porcentaje_iva": 120},
            {"cantidad": 1, "precio": 10, "porcentaje_iva": 15.5},
        ):
            with self.subTest(line=line), self.assertRaises(ValueError):
                billing._calc_iva_lines([line])

    def test_payload_separates_zero_rate_and_taxable_base(self):
        calc = billing._calc_iva_lines([
            {"cantidad": 1, "precio": 50, "porcentaje_iva": 0},
            {"cantidad": 1, "precio": 100, "porcentaje_iva": 15},
        ])
        with mock.patch.object(billing, "_resolve_pos_body_token", return_value="pos-token"), \
             mock.patch.object(billing, "_customer_block", return_value={"razon_social": "Example"}), \
             mock.patch.object(billing, "_next_document_number", return_value="1"):
            payload = billing._build_v1_document_payload(
                tipo_documento="COT", persona_id="p1", lines=[], descripcion="test",
                calc=calc, entity_id="pcdoctor", electronico=False,
            )
        self.assertEqual(payload["subtotal_0"], "50.00")
        self.assertEqual(payload["subtotal_12"], "100.00")
        self.assertEqual(payload["iva"], "15.00")
        self.assertEqual(payload["total"], "165.00")


if __name__ == "__main__":
    unittest.main()
