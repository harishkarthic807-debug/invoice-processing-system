import unittest

from invoice_validation import validate_financial_integrity


class FinancialIntegrityTests(unittest.TestCase):
    def check(self, **changes):
        invoice = {"subtotal": 1000, "cgst": 90, "sgst": 90, "total_amount": 1180}
        invoice.update(changes)
        return validate_financial_integrity(invoice)

    def find(self, result, name):
        return next(check for check in result["checks"] if check["check_name"] == name)

    def test_correct_subtotal_cgst_sgst_total(self):
        self.assertEqual(self.find(self.check(), "Invoice total")["status"], "PASS")

    def test_incorrect_total_fails(self):
        self.assertEqual(self.find(self.check(total_amount=1200), "Invoice total")["status"], "FAIL")

    def test_correct_igst_calculation(self):
        result = self.check(cgst=None, sgst=None, igst=180, total_amount=1180, tax_rate=18, tax_rate_type="combined")
        self.assertEqual(self.find(result, "IGST rate calculation")["status"], "PASS")

    def test_incorrect_cgst_sgst_rates_fail(self):
        result = self.check(cgst=80, sgst=100, tax_rate=18, tax_rate_type="combined")
        self.assertEqual(self.find(result, "CGST rate calculation")["status"], "FAIL")
        self.assertEqual(self.find(result, "SGST rate calculation")["status"], "FAIL")

    def test_line_item_quantity_price_mismatch_identifies_description(self):
        result = self.check(line_items=[{"description": "Consulting", "quantity": 2, "unit_price": 10, "amount": 25}])
        check = self.find(result, "Line item arithmetic")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("Consulting", check["explanation"])

    def test_multiple_items_compare_to_subtotal(self):
        result = self.check(line_items=[
            {"description": "A", "quantity": 2, "unit_price": 300, "amount": 600},
            {"description": "B", "quantity": 1, "unit_price": 400, "amount": 400},
        ])
        self.assertEqual(self.find(result, "Line items vs subtotal")["status"], "PASS")

    def test_discount_is_accounted_for(self):
        self.assertEqual(self.find(self.check(discount=50, total_amount=1130), "Invoice total")["status"], "PASS")

    def test_taxable_amount_after_discount_does_not_double_subtract_discount(self):
        result = self.check(taxable_amount=950, discount=50, total_amount=1121, cgst=85.5, sgst=85.5)
        self.assertEqual(self.find(result, "Invoice total")["status"], "PASS")
        self.assertEqual(self.find(result, "Taxable amount vs subtotal")["status"], "PASS")

    def test_discount_already_reflected_in_taxable_amount_is_subtracted_once(self):
        result = self.check(taxable_amount=950, discount=50, total_amount=1121,
                            cgst=85.5, sgst=85.5, tax_rate=18, tax_rate_type="combined")
        self.assertEqual(self.find(result, "Invoice total")["status"], "PASS")
        self.assertEqual(self.find(result, "CGST rate calculation")["expected_amount"], 85.5)
        self.assertIn("discount already reflected", self.find(result, "Invoice total")["explanation"])

    def test_discount_not_yet_reflected_in_taxable_amount_is_deducted(self):
        result = self.check(taxable_amount=1000, discount=50, total_amount=1121,
                            cgst=85.5, sgst=85.5, tax_rate=18, tax_rate_type="combined")
        self.assertEqual(self.find(result, "Invoice total")["status"], "PASS")
        self.assertEqual(self.find(result, "CGST rate calculation")["expected_amount"], 85.5)
        self.assertIn("less the discount not yet reflected", self.find(result, "CGST rate calculation")["explanation"])

    def test_gst_uses_taxable_amount_instead_of_original_subtotal(self):
        result = self.check(taxable_amount=950, discount=50, total_amount=1121,
                            cgst=85.5, sgst=85.5, tax_rate=18, tax_rate_type="combined")
        self.assertEqual(self.find(result, "SGST rate calculation")["expected_amount"], 85.5)

    def test_partial_cgst_sgst_does_not_assume_missing_component_is_zero(self):
        result = self.check(cgst=90, sgst=None, total_amount=1180)
        total = self.find(result, "Invoice total")
        self.assertEqual(total["status"], "WARNING")
        self.assertIn("missing component is not assumed to be zero", total["explanation"])

    def test_missing_tax_rate_semantics_is_warning(self):
        result = self.check(tax_rate=18, tax_rate_type=None)
        rate_check = self.find(result, "GST rate calculation")
        self.assertEqual(rate_check["status"], "WARNING")
        self.assertIn("combined/individual", rate_check["explanation"])

    def test_individual_component_rate_is_not_halved(self):
        result = self.check(cgst=180, sgst=180, tax_rate=18, tax_rate_type="individual", total_amount=1360)
        self.assertEqual(self.find(result, "CGST rate calculation")["expected_amount"], 180)

    def test_ambiguous_taxable_discount_and_charge_basis_is_warning(self):
        result = self.check(taxable_amount=900, discount=50, freight=20, total_amount=1200)
        total = self.find(result, "Invoice total")
        self.assertEqual(total["status"], "WARNING")
        self.assertIn("does not clearly show", total["explanation"])

    def test_taxable_amount_including_freight_does_not_add_freight_twice(self):
        result = self.check(taxable_amount=1020, freight=20, total_amount=1200)
        self.assertEqual(self.find(result, "Invoice total")["status"], "PASS")

    def test_negative_line_quantity_fails_and_identifies_item(self):
        result = self.check(line_items=[{"description": "Returned units", "quantity": -2, "unit_price": 10, "amount": 20}])
        line = self.find(result, "Line item arithmetic")
        self.assertEqual(line["status"], "FAIL")
        self.assertIn("Returned units", line["explanation"])

    def test_negative_unit_price_fails(self):
        result = self.check(line_items=[{"description": "Hardware", "quantity": 2, "unit_price": -10, "amount": 20}])
        self.assertEqual(self.find(result, "Line item arithmetic")["status"], "FAIL")

    def test_negative_line_amount_fails(self):
        result = self.check(line_items=[{"description": "Credit line", "quantity": 1, "unit_price": 10, "amount": -10}])
        line = self.find(result, "Line item arithmetic")
        self.assertEqual(line["status"], "FAIL")
        self.assertIn("amount is negative", line["explanation"])

    def test_invalid_line_amount_is_warning_not_missing(self):
        result = self.check(line_items=[{"description": "Consulting", "quantity": 1, "unit_price": 10, "amount": "ten"}])
        line = self.find(result, "Line item arithmetic")
        self.assertEqual(line["status"], "WARNING")
        self.assertIn("invalid numeric value for amount", line["explanation"])

    def test_missing_line_value_is_warning_and_named(self):
        result = self.check(line_items=[{"description": "Parts", "quantity": 1, "amount": 10}])
        line = self.find(result, "Line item arithmetic")
        self.assertEqual(line["status"], "WARNING")
        self.assertIn("Parts: missing unit_price", line["explanation"])

    def test_line_sum_with_invoice_level_discount_compares_to_net_taxable_amount(self):
        result = self.check(taxable_amount=950, discount=50,
                            line_items=[{"description": "Service", "quantity": 2, "unit_price": 500, "amount": 1000}])
        self.assertEqual(self.find(result, "Line items vs taxable amount")["status"], "PASS")

    def test_freight_and_additional_charges_do_not_confirm_total_with_incomplete_tax(self):
        result = self.check(cgst=90, sgst=None, freight=20, additional_charges=10, total_amount=1210)
        self.assertEqual(self.find(result, "Invoice total")["status"], "WARNING")
        self.assertNotEqual(self.find(result, "Invoice total")["status"], "FAIL")

    def test_freight_and_additional_charges_are_accounted_for(self):
        self.assertEqual(self.find(self.check(freight=20, additional_charges=10, total_amount=1210), "Invoice total")["status"], "PASS")

    def test_missing_tax_values_are_not_checked(self):
        result = validate_financial_integrity({"subtotal": 1000, "total_amount": 1000})
        self.assertEqual(self.find(result, "Invoice total")["status"], "NOT_CHECKED")

    def test_missing_line_items_are_not_failure(self):
        self.assertEqual(self.find(self.check(), "Line item arithmetic")["status"], "NOT_CHECKED")

    def test_small_rounding_difference_passes(self):
        self.assertEqual(self.find(self.check(total_amount=1180.75), "Invoice total")["status"], "PASS")

    def test_difference_over_tolerance_fails(self):
        self.assertEqual(self.find(self.check(total_amount=1181.01), "Invoice total")["status"], "FAIL")

    def test_insufficient_invoice_data_is_not_checked(self):
        result = validate_financial_integrity({"invoice_number": "A"})
        self.assertEqual(result["status"], "NOT_CHECKED")
        self.assertEqual(result["failed"], 0)

    def test_invoice_validation_contract_is_unchanged(self):
        from invoice_validation import validate_invoice
        self.assertEqual(set(validate_invoice({})), {"is_valid", "issues"})

    def test_confirmed_line_mismatch_flows_into_existing_validation_contract(self):
        from invoice_validation import validate_invoice
        invoice = {
            "invoice_number": "LINE-1", "invoice_date": "2026-11-27",
            "vendor_name": "Vendor", "customer_name": "Customer",
            "subtotal": 1000, "cgst": 90, "sgst": 90, "total_amount": 1180,
            "line_items": [{"description": "Consulting", "quantity": 2, "unit_price": 10, "amount": 25}],
        }
        result = validate_invoice(invoice)
        self.assertFalse(result["is_valid"])
        self.assertTrue(any("Consulting" in issue for issue in result["issues"]))

    def test_igst_invoice_does_not_require_cgst_or_sgst(self):
        from invoice_validation import validate_invoice
        invoice = {
            "invoice_number": "GST-1", "invoice_date": "2026-11-27",
            "vendor_name": "Vendor", "customer_name": "Customer",
            "subtotal": 1000, "igst": 180, "total_amount": 1180,
        }
        self.assertTrue(validate_invoice(invoice)["is_valid"])

    def test_missing_tax_information_is_not_confirmed_total_failure(self):
        from invoice_validation import validate_invoice
        invoice = {
            "invoice_number": "NO-TAX", "invoice_date": "2026-11-27",
            "vendor_name": "Vendor", "customer_name": "Customer",
            "subtotal": 1000, "total_amount": 1180,
        }
        self.assertTrue(validate_invoice(invoice)["is_valid"])


if __name__ == "__main__":
    unittest.main()
