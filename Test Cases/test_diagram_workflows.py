
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from accounting_service import AccountingLedger, AccountingTransaction
from desktop_demo_service import load_complete_demo
from inventory_db import connect, transaction
from inventory_service import InventoryError, InventoryService
from loyalty_service import LoyaltyError, LoyaltyService
from payroll_service import PayrollService
from sample_users import DEMO_USERS


class DiagramWorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'shop.db'
        self.shop = InventoryService(self.path)
        self.owner = self.shop.create_user('Owner', 'owner', 'TestPassword1', 'Owner')
        self.employee = self.shop.create_user('Employee', 'employee', 'TestPassword1', 'Employee')
        self.customer = self.shop.create_user('Customer', 'customer', 'TestPassword1', 'Customer')
        self.today = date.today().isoformat()

    def rows(self, sql, args=()):
        with closing(connect(self.path)) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def recipe(self):
        ingredient = self.shop.add_ingredient('Test rice', 'g', 100, 0, self.owner)
        recipe = self.shop.add_recipe('Test onigiri', 10)
        self.shop.set_recipe_ingredient(recipe, ingredient, 2)
        return ingredient, recipe

    def test_purchase_order_records_creation_time_for_owner_and_employee(self):
        from unittest.mock import patch

        ingredient, _ = self.recipe()
        stamp = '2026-11-30T21:06:28-05:00'
        with patch('inventory_service._today', return_value=stamp):
            confirmed = self.shop.create_purchase_order({ingredient: 10}, user_id=self.owner)
            awaiting = self.shop.create_purchase_order({ingredient: 10}, user_id=self.employee)
        for pid, status, approved_at in ((confirmed,'Confirmed',stamp), (awaiting,'Pending Approval',None)):
            row = self.rows('SELECT orderDate,status,approvedAt FROM InventoryOrder WHERE inventoryOrderID=?',
                            (pid,))[0]
            self.assertEqual(row, {'orderDate':stamp, 'status':status, 'approvedAt':approved_at})

    def test_employee_order_requires_owner_approval_and_invoice_is_atomic(self):
        ingredient, _ = self.recipe()
        supplier = self.shop.add_supplier('Test supplier')
        order = self.shop.create_purchase_order({ingredient: 20}, user_id=self.employee, supplier_id=supplier)
        self.assertEqual(self.shop.purchase_orders()[0]['status'], 'Pending Approval')
        with self.assertRaises(InventoryError):
            self.shop.approveInventoryOrder(order, self.employee)
        with self.assertRaises(InventoryError):
            self.shop.receive_delivery({ingredient: 5}, self.employee, purchase_order_id=order)
        self.shop.approveInventoryOrder(order, self.owner)
        with self.assertRaises(InventoryError):
            self.shop.approveInventoryOrder(order, self.owner)
        approved = self.shop.purchase_orders()[0]
        self.assertTrue(approved['approvedAt'])
        self.assertEqual(approved['approvedByOwnerID'], self.rows('SELECT ownerID FROM "Owner"')[0]['ownerID'])
        for amount in ('2.001', 'nan', '0'):
            with self.assertRaises(InventoryError):
                self.shop.receive_delivery({ingredient: 5}, self.employee, purchase_order_id=order,
                                           purchase_amount=amount, invoice_reference='A-01')
        self.assertEqual(self.shop.inventory()[0]['quantityOnHand'], 100)
        self.shop.receive_delivery({ingredient: 5}, self.employee, purchase_order_id=order,
                                   purchase_amount='2.50', invoice_reference='A-01', invoice_date=self.today)
        with self.assertRaisesRegex(InventoryError, 'already been recorded'):
            self.shop.receive_delivery({ingredient: 5}, self.employee, purchase_order_id=order,
                                       purchase_amount='2.50', invoice_reference='a-01')
        self.assertEqual(self.shop.inventory()[0]['quantityOnHand'], 105)
        invoice, = self.rows('SELECT * FROM SupplierInvoice')
        self.assertEqual((invoice['amount'], invoice['status'], invoice['supplierID']), (2.5, 'Validated', supplier))
        posts = AccountingLedger(self.path).getTransactions()
        self.assertEqual([(row['sourceType'], row['sourceID']) for row in posts],
                         [('Delivery', invoice['deliveryTransactionID'])])

    def test_availability_and_price_snapshot_preserve_old_orders(self):
        _, recipe = self.recipe()
        order = self.shop.create_customer_order({recipe: 2}, self.employee)
        with transaction(self.path) as db:
            db.execute('UPDATE Recipe SET price=12 WHERE recipeID=?', (recipe,))
        self.shop.set_menu_availability(recipe, False, user_id=self.employee)
        self.assertEqual(self.shop.recipes(available_only=True), [])
        with self.assertRaises(InventoryError):
            self.shop.create_customer_order({recipe: 1}, self.employee)
        with self.assertRaises(InventoryError):
            self.shop.set_menu_availability(recipe, True, user_id=self.customer)
        self.assertEqual(self.shop.order_recipes(order)[0]['price'], 10)
        self.assertEqual(self.shop.order_details(order)['totalAmount'], 20)
        with transaction(self.path) as db:
            db.execute('UPDATE OrderRecipe SET unitPrice=NULL WHERE orderID=?', (order,))
        self.assertEqual(self.shop.order_recipes(order)[0]['price'], 'Price Not Recorded')
        self.assertEqual(self.shop.order_details(order)['totalAmount'], 20)

    def test_payments_loyalty_summary_and_stale_checkout(self):
        ingredient, recipe = self.recipe()
        loyalty = LoyaltyService(self.path)
        cid = loyalty.customer_id_for_user(self.customer)
        loyalty.enroll_existing_customer(self.customer, self.employee)
        first = self.shop.create_customer_order({recipe: 1}, self.employee, cid)
        loyalty.complete_order_with_loyalty(self.employee, cid, first, payment_method='Cash')
        reward = loyalty.create_reward(self.owner, 'Two off', 10, 2)
        second = self.shop.create_customer_order({recipe: 1}, self.employee, cid)
        with self.assertRaises(InventoryError):
            loyalty.complete_order_with_loyalty(self.employee, cid, second, reward_id=reward,
                                                payment_method='External card', expected_amount=9)
        self.assertEqual(self.shop.inventory()[0]['quantityOnHand'], 98)
        self.assertEqual(self.shop.order_details(second)['status'], 'Pending')
        self.assertEqual(len(self.rows('SELECT * FROM Payment')), 1)
        loyalty.complete_order_with_loyalty(self.employee, cid, second, reward_id=reward,
                                            payment_method='External card', expected_amount=8)
        self.assertEqual(self.shop.order_details(second)['paymentAmount'], 8)
        with self.assertRaises(LoyaltyError):
            loyalty.complete_order_with_loyalty(self.employee, cid, second, reward_id=reward,
                                                payment_method='External card')
        with self.assertRaises(LoyaltyError):
            loyalty.viewLoyaltyReports(self.employee, self.today, self.today)
        report = loyalty.viewLoyaltyReports(self.owner, '2000-01-01', '2099-12-31')
        self.assertEqual((report['activeCustomers'], report['pointsEarned'], report['pointsRedeemed'],
                          report['discounts']), (1, 180, 10, 2))
        self.assertEqual(report['rewards'], [{'rewardID': reward, 'name': 'Two off', 'redemptions': 1}])
        self.assertEqual(loyalty.viewLoyaltyReports(self.owner, '2000-01-01', '2000-01-01')['activeCustomers'], 0)

    def test_issued_stub_is_reopened_without_reissuing(self):
        pay = PayrollService(self.path)
        employee = pay.employees(self.owner)[0].employeeID
        pay.set_hourly_rate(self.owner, employee, 20)
        run = pay.open_payroll(self.owner, self.today)
        pay.enter_hours(self.owner, run, employee, 8)
        pay.calculate(self.owner, run)
        pay.approvePayroll(self.owner, run)
        first = pay.pay_stubs(self.owner, run)
        with transaction(self.path) as db:
            db.execute('UPDATE "User" SET name=? WHERE userID=?', ('Renamed employee', self.employee))
        self.assertEqual(pay.pay_stubs(self.owner, run), first)
        stub, = self.rows('SELECT * FROM PayStub')
        self.assertEqual((stub['issuedDate'], stub['netAmount']), (self.today, 128))
        self.assertIn(f"Pay stub #{stub['payStubID']}", first[0])

    def test_reconciliation_returns_false_while_flags_are_open(self):
        ledger = AccountingLedger(self.path)
        for description in ('First', 'Second'):
            ledger.addTransaction(AccountingTransaction(None, 'Expense', self.today, description, 'REF', 5))
        self.assertFalse(ledger.reconcile())
        report = ledger.reconcile_with_report()
        self.assertEqual(report['flaggedCount'], 2)
        for flag in ledger.getDiscrepancies('Flagged'):
            ledger.resolveDiscrepancy(flag['discrepancyID'])
        self.assertTrue(ledger.reconcile())

    def test_checkout_records_completion_time_and_includes_same_day_sale(self):
        from unittest.mock import patch

        _, recipe = self.recipe()
        loyalty = LoyaltyService(self.path)
        loyalty.enroll_existing_customer(self.customer, self.owner)
        cid = loyalty.customer_id_for_user(self.customer)
        with patch('inventory_service._today', return_value='2026-11-29T21:30:00-05:00'):
            oid = self.shop.create_customer_order({recipe: 1}, self.owner, cid)
        completed_at = '2026-11-30T20:35:09-05:00'
        with patch('inventory_service._today', return_value=completed_at):
            result = loyalty.complete_order_with_loyalty(self.owner, cid, oid, payment_method='Cash')
        ledger = AccountingLedger(self.path)
        rows = ledger.getTransactions('2026-11-30', '2026-11-30')
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['sourceID'], rows[0]['amount'], rows[0]['transactionDate']),
                         (oid, 10, completed_at))
        self.assertEqual(self.shop.order_details(oid)['paymentAmount'], 10)
        self.assertEqual(result['pointsEarned'],100)
        self.assertEqual(loyalty.transaction_history(cid)[0]['transactionDate'], completed_at)
        self.assertEqual(self.rows('SELECT transactionDate FROM InventoryTransaction WHERE customerOrderID=?',
                                    (oid,))[0]['transactionDate'], completed_at)
        self.assertEqual(self.shop.customer_orders()[0]['orderDate'], '2026-11-29T21:30:00-05:00')

    def test_complete_demo_seeds_new_records_and_is_repeat_safe(self):
        self.assertFalse(load_complete_demo(self.shop, self.owner)['already_loaded'])
        self.assertEqual(len(self.shop.customer_orders()), 100)
        from trend_prediction_service import BusinessData
        self.assertGreaterEqual(len(BusinessData('Sales', self.path).retrieve_data()), 26)
        for username, _, role, *_ in DEMO_USERS:
            self.assertEqual(self.shop.login(username, 'test1234')['role'], role)
        for table in ('SupplierInvoice', 'Payment', 'PayStub', 'MenuItem'):
            self.assertTrue(self.rows(f'SELECT * FROM "{table}" LIMIT 1'), table)
        self.assertFalse(self.rows('SELECT * FROM OrderRecipe WHERE unitPrice IS NULL'))
        self.assertTrue(self.rows("SELECT * FROM InventoryOrder WHERE status='Pending Approval'"))
        ready = next(order for order in self.shop.purchase_orders() if order['notes']=='Demo rice delivery')
        self.assertEqual(ready['status'], 'Confirmed')
        lines = self.shop.purchase_order_lines(ready['inventoryOrderID'])
        self.assertEqual([(row['ingredientName'], row['quantityOrdered'], row['receivedQuantity']) for row in lines],
                         [('Sushi Rice', 2000, 0)])
        self.assertEqual(self.rows('PRAGMA foreign_key_check'), [])
        smallest_reward = min(r['pointsCost'] for r in LoyaltyService(self.path).rewards())
        accounts = self.rows('SELECT pointsBalance FROM LoyaltyAccount')
        self.assertEqual(len(accounts), 5)
        self.assertTrue(all(row['pointsBalance'] >= smallest_reward for row in accounts))
        reserves = self.rows('''SELECT ri.ingredientID, SUM(12 * ri.quantityRequired) AS need
                                 FROM RecipeIngredient ri GROUP BY ri.ingredientID''')
        pending = {r['ingredientID']: r['need'] for r in self.rows('''
            SELECT ri.ingredientID,SUM(ri.quantityRequired*line.quantity) AS need
            FROM "Order" o JOIN OrderRecipe line ON line.orderID=o.orderID
            JOIN RecipeIngredient ri ON ri.recipeID=line.recipeID
            WHERE o.status='Pending' GROUP BY ri.ingredientID''')}
        stock = {r['ingredientID']: r['quantityOnHand'] for r in self.shop.inventory()}
        for row in reserves:
            self.assertGreaterEqual(stock[row['ingredientID']],
                                    row['need']+pending.get(row['ingredientID'],0))

        self.assertTrue(load_complete_demo(self.shop, self.owner)['already_loaded'])

