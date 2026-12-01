"""Run: python inventory_cli.py  (no third-party packages required)."""
from __future__ import annotations
from user_identity_service import role_id, user_id_for_role

from getpass import getpass
from datetime import date
import sqlite3

from inventory_service import (InventoryError, InventoryService, InsufficientStockError,
                               NO_PAYMENT_DUE, PAYMENT_METHODS)
from demo_tools import (backup_database, list_backups, reset_database, restore_database,
                        populate_trend_history, populate_accounting_activity,
                        populate_payroll_activity)
from sample_users import load_sample_users
from profile_service import ProfileError, ProfileNotFoundError, ProfileService
from feedback_service import FeedbackError, FeedbackStorageError, FeedbackService, Feedback
from user_management_service import UserManagementService
from loyalty_service import LoyaltyError, LoyaltyService, AccountNotFoundError
from payroll import DEDUCTION_RATE, OVERTIME_MULTIPLIER, Payroll, PayrollError
from payroll_service import PayrollService
from accounting_service import AccountingError, AccountingLedger, AccountingTransaction, TRANSACTION_TYPES
from trend_prediction_service import TrendPredictingDashboard


def heading(text: str) -> None:
    print(f"\n{'=' * 65}\n{text}\n{'=' * 65}")


def table(rows: list[dict], columns: list[tuple[str, str]]) -> None:
    if not rows:
        print("  No records found.")
        return
    widths = [min(30, max(len(title), *(len(str(row.get(key, "") or "")) for row in rows)))
              for key, title in columns]
    print("  " + "  ".join(title.ljust(w) for (_, title), w in zip(columns, widths)))
    print("  " + "  ".join("-" * w for w in widths))
    for row in rows:
        values = []
        for (key, _), width in zip(columns, widths):
            value = row.get(key, "")
            if isinstance(value, float):
                value = f"{value:g}"
            shown = " ".join(str(value if value is not None else "").split())
            if len(shown) > width:
                shown = (shown[:width-3] + "...") if width >= 4 else shown[:width]
            values.append(shown.ljust(width))
        print("  " + "  ".join(values))


def prompt(text: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default is not None else ""
    value = input(f"{text}{suffix}: ").strip()
    return value or (default if default is not None else "")


def ask_number(text: str, *, minimum: float = 0, allow_zero: bool = False,
               default: float | None = None, optional: bool = False) -> float | None:
    while True:
        raw = prompt(text, str(default) if default is not None else None)
        if not raw and optional:
            return None
        try:
            from math import isfinite
            qty = float(raw)
            if isfinite(qty) and qty >= minimum and (qty != 0 or allow_zero):
                return qty
        except ValueError:
            pass
        print("  Please enter a valid number", "(zero allowed)." if allow_zero else "greater than zero.")


def ask_id(text: str, optional: bool = False) -> int | None:
    while True:
        raw = prompt(text)
        if not raw and optional:
            return None
        try:
            result = int(raw)
            if result > 0:
                return result
        except ValueError:
            pass
        print("  Enter a valid positive whole-number ID.")


def ask_account_user_id(svc, text, role, optional=False):
    while True:
        value=ask_id(text.strip("'\""),optional=optional)
        if value is None:return None
        try:return role_id(svc.db_path,value,role)
        except InventoryError as exc:print(f'  {exc}')


def confirm(text: str, default_yes: bool = False) -> bool:
    option = prompt(text + " (y/n)", "y" if default_yes else "n").casefold()
    return option in {"y", "yes"}


def optional_cad_amount(label: str) -> float | None:
    """Blank means that no financial valuation has been provided."""
    from decimal import Decimal, InvalidOperation
    while True:
        raw = prompt(label)
        if not raw:
            return None
        try:
            amount = Decimal(raw)
            if amount.is_finite() and amount > 0 and amount == amount.quantize(Decimal('0.01')):
                return float(amount)
        except (InvalidOperation, ValueError):
            pass
        print('  Enter a positive dollar amount with at most two decimals, or leave it blank.')


def inventory_view(svc: InventoryService) -> None:
    items = svc.inventory()
    for i in items:
        i["low"] = "LOW" if i["quantityOnHand"] < i["reorderLevel"] else "OK"
    table(items, [("ingredientID", "ID"), ("ingredientName", "Ingredient"),
                  ("quantityOnHand", "In stock"), ("unit", "Unit"),
                  ("reorderLevel", "Reorder at"), ("low", "Status")])


def create_ingredient(svc: InventoryService, user: dict) -> None:
    heading("Add ingredient")
    name = prompt("Ingredient name")
    unit = prompt("Unit (e.g. g, sheets, ml, pieces)")
    amount = ask_number("Starting quantity", allow_zero=True)
    level = ask_number("Reorder level", allow_zero=True)
    if confirm(f"Save {name} with {amount:g} {unit} in stock?", True):
        print(f"  Ingredient #{svc.add_ingredient(name, unit, amount, level, user['userID'])} created.")
        inventory_view(svc)


def set_reorder(svc: InventoryService) -> None:
    heading("Set reorder level")
    inventory_view(svc)
    item_id = ask_id("Ingredient ID")
    level = ask_number("New reorder level", allow_zero=True)
    svc.set_reorder_level(item_id, level)
    print("  Reorder level saved. Alerts updated.")
    inventory_view(svc)


def adjustment(svc: InventoryService, user: dict) -> None:
    heading("Manual inventory adjustment")
    inventory_view(svc)
    item_id = ask_id("Ingredient ID (blank to return)", optional=True)
    if item_id is None:
        return
    action = prompt("Add or remove inventory (a/r)").casefold()
    if action not in {"a", "r"}:
        print("  Cancelled: select a or r.")
        return
    qty = ask_number("Quantity to adjust")
    notes = prompt("Reason / notes")
    print('  A stock adjustment has no monetary value unless one is provided.')
    accounting_amount = optional_cad_amount('Adjustment value in CAD (blank if unknown)')
    word = "add" if action == "a" else "remove"
    if confirm(f"Confirm: {word} {qty:g} from ingredient #{item_id}?"):
        new_level = svc.updateQuantity(item_id, word, qty, user["userID"], notes,
                                     accounting_amount=accounting_amount)
        print(f"  Saved. New stock level: {new_level:g}.")
        if accounting_amount is not None:
            print(f'  Inventory Adjustment value of ${accounting_amount:,.2f} posted to Accounting Ledger.')
        else:
            print('  Quantity recorded only; no financial adjustment posted without a value.')
        inventory_view(svc)


def suppliers_menu(svc: InventoryService) -> None:
    heading("Suppliers")
    table(svc.suppliers(), [("supplierID", "ID"), ("name", "Supplier"),
                            ("contactInfo", "Contact")])
    if confirm("Add a new supplier?"):
        supplier_id = svc.add_supplier(prompt("Supplier name"), prompt("Contact information"))
        print(f"  Supplier #{supplier_id} created.")


def collect_lines(svc: InventoryService, *, receipt_order_id: int | None = None) -> dict[int, float]:
    if receipt_order_id is None:
        inventory_view(svc)
    else:
        lines = [r for r in svc.purchase_order_lines(receipt_order_id) if r["remaining"] > 1e-8]
        if not lines:
            raise InventoryError("No outstanding ingredients for that purchase order.")
        table(lines, [("ingredientID", "ID"), ("ingredientName", "Ingredient"),
                      ("remaining", "Outstanding"), ("unit", "Unit")])
    print("  Enter each ingredient ID and quantity. Leave ID blank when finished.")
    quantities: dict[int, float] = {}
    while True:
        ingredient_id = ask_id("Ingredient ID (blank to finish)", optional=True)
        if ingredient_id is None:
            break
        qty = ask_number("Quantity")
        if ingredient_id in quantities:
            print("  Replacing the previously entered amount for this ingredient.")
        quantities[ingredient_id] = qty
    return quantities


def delivery(svc: InventoryService, user: dict) -> None:
    heading("Receive supplier delivery")
    table(svc.suppliers(), [("supplierID", "ID"), ("name", "Supplier")])
    supplier_id = ask_id("Supplier ID (blank if unknown)", optional=True)
    po_id = None
    if confirm("Is this delivery linked to a confirmed inventory purchase order?"):
        show_purchase_orders(svc)
        po_id = ask_id("Purchase order ID (blank to cancel)", optional=True)
        if po_id is None:
            print('  Delivery cancelled. No stock or accounting entry was saved.')
            return
    items = collect_lines(svc, receipt_order_id=po_id)
    if not items:
        print("  No items selected. Nothing saved.")
        return
    print('  Enter the invoice amount to record a validated invoice and corresponding accounting Purchase.')
    purchase_amount = optional_cad_amount('Supplier invoice amount in CAD (blank if not available)')
    invoice_reference = (prompt('Supplier invoice/reference (blank = generated reference)')
                         if purchase_amount is not None else '')
    invoice_date = (prompt('Invoice date (YYYY-MM-DD, blank = today)')
                    if purchase_amount is not None else '')
    print("  Receiving:", ", ".join(f"#{key}: +{qty:g}" for key, qty in items.items()))
    if purchase_amount is not None:
        print(f'  Accounting Purchase: ${purchase_amount:,.2f} CAD' +
              (f' | Reference: {invoice_reference}' if invoice_reference else ' | Automatic reference'))
    if confirm("Confirm receipt?"):
        accounting_id = svc.receive_delivery(items, user["userID"], supplier_id, po_id,
                                             purchase_amount=purchase_amount,
                                             invoice_reference=invoice_reference, invoice_date=invoice_date)
        print("  Delivery recorded. Inventory updated.")
        if accounting_id is not None:
            print(f'  Purchase posted to Accounting Ledger as transaction #{accounting_id}.')
        else:
            print('  No invoice or financial Purchase was recorded because no invoice amount was entered.')
        inventory_view(svc)


def show_recipes(svc: InventoryService, *, available_only: bool = False) -> None:
    rows = svc.recipes(available_only=available_only)
    for row in rows:
        row['availability'] = 'Available' if row['isAvailable'] else 'Unavailable'
    table(rows, [("recipeID", "ID"), ("name", "Recipe"), ("price", "Price"),
                 ("availability", "Menu status")])


def edit_recipe(svc: InventoryService) -> None:
    heading("Create or edit recipe")
    show_recipes(svc)
    if confirm("Create a new recipe?"):
        recipe_id = svc.add_recipe(prompt("Recipe name"), ask_number("Menu price", allow_zero=True))
        print(f"  Recipe #{recipe_id} created.")
    else:
        recipe_id = ask_id("Existing recipe ID")
    inventory_view(svc)
    print("  Each quantity below is the amount needed to make ONE serving.")
    print("  Enter ingredient IDs one at a time. Blank ID finishes.")
    while True:
        ingredient_id = ask_id("Ingredient ID (blank to finish)", optional=True)
        if ingredient_id is None:
            break
        if confirm("Remove this ingredient from the recipe?"):
            svc.remove_recipe_ingredient(recipe_id, ingredient_id)
            print("  Removed.")
        else:
            qty = ask_number("Required quantity per serving")
            svc.set_recipe_ingredient(recipe_id, ingredient_id, qty)
            print("  Recipe ingredient saved.")
    show_recipe_details(svc, recipe_id)


def show_recipe_details(svc: InventoryService, recipe_id: int) -> None:
    table(svc.recipe_ingredients(recipe_id),
          [("ingredientID", "ID"), ("ingredientName", "Ingredient"),
           ("quantityRequired", "Per serving"), ("unit", "Unit"),
           ("quantityOnHand", "Available")])


def recipes_menu(svc: InventoryService, user: dict) -> None:
    heading("Recipes")
    show_recipes(svc)
    action = prompt("[v] View ingredients | [a] Set menu availability | [enter] Back").lower()
    if action == 'v':
        show_recipe_details(svc, ask_id("Recipe ID"))
    elif action == 'a':
        item_id = ask_id("Recipe ID")
        status = prompt("[a] Available | [u] Unavailable | [enter] Cancel").lower()
        if status in ('a', 'u'):
            svc.set_menu_availability(item_id, status == 'a', user_id=user['userID'])
            print("  Menu availability updated.")


def order_create(svc: InventoryService, user: dict) -> None:
    heading("Create customer order")
    show_recipes(svc, available_only=True)
    print("  Add recipes. Leave recipe ID blank to finish.")
    items: dict[int, int] = {}
    while True:
        recipe_id = ask_id("Recipe ID (blank to finish)", optional=True)
        if recipe_id is None:
            break
        count = ask_number("Number of servings")
        if not count.is_integer():
            print("  Servings must be whole numbers.")
            continue
        items[recipe_id] = items.get(recipe_id, 0) + int(count)
    if not items:
        print("  Order cancelled.")
        return
    print('  Customer User IDs can be found under 5 → 9 (List customer users).')
    print('  Leave Customer ID blank for an unlinked order; it can be assigned while Pending.')
    customer_id = ask_account_user_id(svc,"'Customer User ID for loyalty (optional)",'Customer', optional=True)
    if confirm("Save customer order as Pending?", True):
        order_id = svc.create_customer_order(items, user["userID"], customer_id)
        print(f"  Customer order #{order_id} saved as Pending. No stock deducted yet.")
        if confirm("Mark this order Completed now and deduct ingredients?", True):
            complete_order_flow(svc, user, order_id)


def complete_order_flow(svc: InventoryService, user: dict, order_id: int) -> None:
    """One guided completion flow, shared by immediate and previously Pending orders."""
    order = svc.order_details(order_id)
    if order['status'] != 'Pending':
        raise InventoryError('Only a Pending order can be completed. No stock or points were changed.')
    customer_id = order['customerID']
    if customer_id is not None:
        print(f'  Linked Customer ID: {customer_id}')
        if confirm('Change the Customer ID while this order is Pending?'):
            replacement = ask_account_user_id(svc,"'New Customer User ID (blank keeps current)",'Customer', optional=True)
            if replacement is not None:
                svc.set_order_customer(order_id, replacement)
                customer_id = replacement
    else:
        print('  This order has no Customer ID. Completing without one will not earn loyalty points.')
        customer_id = ask_account_user_id(svc,"'Customer User ID (blank for no loyalty)",'Customer', optional=True)
        if customer_id is not None:
            svc.set_order_customer(order_id, customer_id)

    loyalty = None
    reward_id = None
    if customer_id is not None:
        loyalty = LoyaltyService(svc.db_path)
        status = loyalty.customer_status(customer_id)
        if not status['accountActive']:
            print('  This Customer login is inactive. An Owner can enable it under 20 → 6.')
            loyalty = None
        elif status['loyaltyAccountID'] is None:
            print(f"  {status['name']} has not enrolled in loyalty yet (5 → 2).")
            if confirm('Enroll this customer now so the order earns points?'):
                loyalty.enroll_existing_customer(status['userID'], user['userID'])
            else:
                print('  The order can be completed without points. Enroll before completing to earn automatically.')
                loyalty = None
        elif status['loyaltyStatus'] != 'Active':
            print('  Loyalty is suspended. An Owner must reactivate it using 5 → 8 to earn or redeem points.')
            loyalty = None

    if loyalty is not None:
        loyalty.ensure_sample_rewards()
        account = loyalty.retrieve_customer_account(customer_id)
        print(f"  Loyalty account: {account['name']} | balance: {account['pointsBalance']} points")
        rewards = [r for r in loyalty.display_available_rewards(customer_id)
                   if r['affordable'] and r['discountAmount'] <= order['totalAmount']]
        if rewards:
            print('  Available discounts for this order:')
            table(rewards, [('rewardID', 'Reward ID'), ('name', 'Reward'),
                            ('pointsCost', 'Points needed'), ('discountAmount', 'CAD off')])
            reward_id = ask_id('Apply Reward ID (blank = save points)', optional=True)
        else:
            print('  No discounts are currently affordable and applicable to this order; points will still be earned.')
        quote = loyalty.preview_purchase(customer_id, order_id, reward_id=reward_id)
        print(f'  Order: ${quote.purchase_amount:.2f} CAD | reward: -${quote.discount_amount:.2f} CAD '
              f'| amount due: ${quote.final_amount:.2f} CAD')
        print(f'  Loyalty points: {quote.previous_balance} - {quote.points_redeemed} '
              f'+ {quote.points_earned} = {quote.new_balance}')
    amount_due = float(quote.final_amount) if loyalty is not None else order['totalAmount']
    print(f'  Amount due: ${amount_due:.2f} CAD. Record payment received outside the app.')
    if amount_due:
        options = {str(index): method for index, method in enumerate(PAYMENT_METHODS, 1)}
        for key, label in options.items():
            print(f'  {key}. {label}')
        method = options.get(prompt('Payment method (blank to cancel)'))
        if method is None:
            print('  No payment or order completion recorded.')
            return
    else:
        method = NO_PAYMENT_DUE
    if not confirm('Complete order and deduct inventory' +
                   (' (including loyalty points)' if loyalty else ' (no loyalty points)') + '?'):
        print('  Completion cancelled; order remains Pending. No stock or points deducted.')
        return
    if loyalty is None:
        result = svc.completeOrder(order_id, user['userID'],payment_method=method,expected_amount=amount_due)
        print(f"  Completed order #{result['order_id']}. No loyalty transaction recorded.")
    else:
        result = loyalty.complete_order_with_loyalty(user['userID'], customer_id,
                                                    order_id, reward_id=reward_id,
                                                    payment_method=method, expected_amount=amount_due)
        print(f"  Completed order #{result['order_id']}. Stock deducted and "
              f"{result['pointsEarned']} loyalty points earned.")
        print('\n' + loyalty.generate_receipt(result['loyaltyTransactionID']))
    if result.get('accounting_transaction_id') is not None:
        print(f"  Sale posted to Accounting Ledger as transaction #{result['accounting_transaction_id']}.")
    elif result.get('finalAmount', order['totalAmount']) == 0:
        print('  No financial Sale posted: this order has a zero-dollar total after discounts.')
    inventory_view(svc)


def show_orders(svc: InventoryService) -> None:
    table(svc.customer_orders(), [("orderID", "Order ID"), ("orderDate", "Date"),
                                  ("status", "Status"), ("customerID", "Customer ID"),
                                  ("totalAmount", "Total"),
                                  ("recipesCount", "Recipe lines")])


def orders_menu(svc: InventoryService, user: dict) -> None:
    heading("Customer orders")
    show_orders(svc)
    order_id = ask_id("Order ID (blank to return)", optional=True)
    if order_id is None:
        return
    table(svc.order_recipes(order_id), [("recipeID", "ID"), ("name", "Recipe"),
                                        ("quantity", "Servings"), ("price", "Unit price")])
    order = svc.order_details(order_id)
    if order['paymentMethod'] is not None:
        print(f"  Payment: {order['paymentMethod']} | ${order['paymentAmount']:.2f} CAD | {order['paymentStatus']}")
    delete = " | [d] Delete order" if user['role']=='Owner' else ""
    action = prompt(f"[c] Complete | [x] Cancel pending order{delete} | [enter] Back").lower()
    if action == "c":
        complete_order_flow(svc, user, order_id)
    elif action == "x" and confirm("Cancel order?"):
        svc.cancel_customer_order(order_id)
        print("  Order cancelled; no stock was deducted.")
    elif action == "d" and user['role']=='Owner':
        print("  Stock, payments, loyalty and accounting history will be retained.")
        if confirm(f"Remove order #{order_id} from Orders and forecasts?"):
            svc.delete_customer_order(order_id,user['userID'])
            print("  Order removed from Orders and forecasts.")


def alerts_menu(svc: InventoryService) -> None:
    heading("Low-stock alerts")
    print("  An alert is raised when stock is BELOW the reorder level.")
    table(svc.alerts(), [("alertID", "Alert ID"), ("ingredientName", "Ingredient"),
                         ("quantityOnHand", "In stock"), ("reorderLevel", "Reorder at"),
                         ("unit", "Unit"), ("status", "Status")])
    alert_id = ask_id("Alert ID (blank to return)", optional=True)
    if alert_id is None:
        return
    action = prompt("[r] Mark reviewed | [c] Close | [enter] Back").lower()
    if action in {"r", "c"}:
        svc.update_alert(alert_id, "Reviewed" if action == "r" else "Closed")
        print("  Alert updated.")
        if action == "c":
            print("  Note: if inventory changes while still low, a new alert can be raised.")


def purchase_create(svc: InventoryService, user: dict) -> None:
    heading("Create inventory purchase order")
    active = svc.alerts()
    if active:
        table(active, [("ingredientID", "ID"), ("ingredientName", "Low-stock ingredient"),
                       ("quantityOnHand", "In stock"), ("reorderLevel", "Reorder at")])
    else:
        print("  No active alerts. You may still order ingredients.")
    items = collect_lines(svc)
    if not items:
        print("  Nothing selected.")
        return
    notes = prompt("Notes")
    if confirm("Confirm and save this purchase order?"):
        po_id = svc.create_purchase_order(items, notes, user_id=user['userID'])
        status = 'Confirmed' if user['role']=='Owner' else 'Pending Approval'
        print(f"  Inventory purchase order #{po_id} saved as {status}.")
        print("  Inventory will increase only when its delivery is received.")


def show_purchase_orders(svc: InventoryService) -> None:
    table(svc.purchase_orders(),
          [("inventoryOrderID", "PO ID"), ("orderDate", "Date"),
           ("status", "Status"), ("itemsCount", "Lines"), ("notes", "Notes")])


def purchase_menu(svc: InventoryService, user: dict) -> None:
    heading("Inventory purchase orders")
    show_purchase_orders(svc)
    po_id = ask_id("Purchase order ID (blank to return)", optional=True)
    if po_id is not None:
        table(svc.purchase_order_lines(po_id),
              [("ingredientID", "ID"), ("ingredientName", "Ingredient"),
               ("quantityOrdered", "Ordered"), ("receivedQuantity", "Received"),
               ("remaining", "Remaining"), ("unit", "Unit")])
        if user['role']=='Owner' and any(row['inventoryOrderID']==po_id and row['status']=='Pending Approval'
                                        for row in svc.purchase_orders()):
            if confirm(f'Approve purchase order #{po_id} for receiving?'):
                svc.approveInventoryOrder(po_id,user['userID'])
                print('  Purchase order approved.')


def transaction_history(svc: InventoryService) -> None:
    heading("Recent inventory transactions (newest first)")
    table(svc.transactions(), [("transactionID", "ID"), ("transactionDate", "Date"),
                               ("ingredientName", "Ingredient"), ("transactionType", "Type"),
                               ("quantity", "Change"), ("unit", "Unit"),
                               ("customerOrderID", "Order"), ("inventoryOrderID", "PO")])


def _owner_recheck(svc: InventoryService, user: dict) -> None:
    """Reverify the Owner before sensitive database-management actions."""
    password = getpass("Re-enter your account password to continue: ")
    check = svc.login(user["username"], password)
    if check["userID"] != user["userID"] or check["role"] != "Owner":
        raise InventoryError("Owner verification failed.")


def _reset_confirmation() -> bool:
    print("  WARNING: ALL BUSINESS DATA in btm495.db will be replaced, including")
    print("  loyalty, payroll, accounting and other shared records.")
    print("  The full current database will be backed up automatically first.")
    return prompt("  Type RESET to confirm (anything else cancels)") == "RESET"


def demo_data_menu(svc: InventoryService, user: dict) -> None:
    """Load independent optional sample datasets without resetting stored records."""
    while True:
        heading('LOAD SAMPLE DATA | Owner only')
        print('''
   1. Starter shop: inventory, recipes, suppliers and sample orders (empty only)
   2. Trend history: 12 days of orders, stock usage and ledger Sales
      (requires option 1; includes a valued restock if stock is insufficient)
   3. Accounting examples: 10 manual entries and a duplicate-reference example
      (works with or without starter shop data)
   4. Paid payroll example: employee hours, pay stubs and ledger Expense
      (requires an active Employee with an hourly rate under 17 -> 7)
   0. Back to Demo / Database Management (blank also returns)
''')
        choice = prompt('Select sample dataset')
        if choice in ('', '0'):
            return
        if choice not in ('1', '2', '3', '4'):
            print('  Invalid choice. Select 0–4.')
            continue
        warnings = {
            '1': 'Adds 14 ingredients, 7 recipes, suppliers and 5 shop orders. '
                 'Requires empty inventory; existing accounts remain.',
            '2': 'Adds 12 historical dates of completed orders, deducts recipe stock and '
                 'posts their actual Sales. Restocks and records a sample supplier '
                 'invoice if needed. Existing real orders stay untouched.',
            '3': 'Adds 10 fictional accounting records, including a repeated invoice '
                 'reference for option 18 -> 5 reconciliation testing.',
            '4': 'Creates an example payroll for up to 3 active rated Employees, marks '
                 'it Paid and posts its expense. No real payments are sent.',
        }
        print('  ' + warnings[choice])
        if not confirm('Load this sample dataset?'):
            print('  Cancelled; no sample records added.')
            input('\nPress Enter to continue...')
            continue
        try:
            _owner_recheck(svc, user)
            loaders = {
                '1': lambda: svc.load_demo_data(user['userID']),
                '2': lambda: populate_trend_history(svc, user['userID']),
                '3': lambda: populate_accounting_activity(svc, user['userID']),
                '4': lambda: populate_payroll_activity(svc, user['userID']),
            }
            summary = loaders[choice]()
            print('  Sample records saved: ' + ', '.join(
                f'{k.replace("_", " ")}: {v}' for k, v in summary.items()))
            if choice == '1':
                print('  Includes low stock, completed/pending orders and a partial delivery.')
                inventory_view(svc)
            elif choice == '2':
                print('  Review the new results under option 19 for trends and 18 for Sales/Purchases.')
            elif choice == '3':
                print('  Use 18 -> 2 to view these entries and 18 -> 5 to find the sample duplicate.')
            elif choice == '4':
                print('  Use 17 to view the paid payroll and 18 to see its linked expense.')
        except (InventoryError, sqlite3.Error, PayrollError, AccountingError) as exc:
            print(f'  Sample data was not loaded: {exc}')
            print('  No partial records from that dataset were saved.')
        input('\nPress Enter to continue...')


def demo_menu(svc: InventoryService, user: dict) -> bool:
    """Owner-only: return True if reset/restore requires a fresh login."""
    if user["role"] != "Owner":
        raise InventoryError("Only owners can manage demo data and database backups.")
    while True:
        heading("DEMO / DATABASE MANAGEMENT (OWNER ONLY)")
        print('''
   1. Load sample data (shop, accounting, trends and payroll)
   2. Create a backup of the current database (no data changed)
   3. BACKUP + RESET entire database + load fresh demo data
      (keep existing login accounts)
   4. BACKUP + RESET entire database to empty business tables
      (keep existing login accounts)
   5. Restore a previous database backup (current database backed up first)
   6. BACKUP + FACTORY RESET entire database (including login accounts)
   7. Load 8 fictional sample users and profiles (ONLY on request)
   0. Back to main menu
''')
        choice = prompt("Select demo option")
        if choice == "0":
            return False
        if choice == "1":
            demo_data_menu(svc, user)
            continue
        elif choice == "7":
            print("  Import 8 fictional accounts: 1 Owner, 2 Employees, 5 Customers.")
            print("  Existing accounts and other business data will not be overwritten.")
            if confirm("Load missing sample users and profiles now?"):
                _owner_recheck(svc, user)
                result = load_sample_users(svc, user["userID"])
                print(f'  Imported {result["created"]} sample accounts; '
                      f'{result["already_present"]} already existed and were not changed.')
                print("  Optional sample usernames and passwords are listed in README.md.")
            else:
                print("  Cancelled; no sample users created.")
        elif choice == "2":
            if confirm("Create a database backup now?", True):
                backup_path = backup_database(svc)
                print(f"  Backup created: {backup_path}")
        elif choice in {"3", "4", "6"}:
            if not _reset_confirmation():
                print("  Reset cancelled. No data changed.")
                continue
            _owner_recheck(svc, user)
            path = reset_database(svc, user["userID"], with_demo=choice == "3",
                                  preserve_accounts=choice != "6")
            print(f"  Backup of previous database: {path}")
            print("  Reset completed. Returning to login.")
            if choice == "6":
                print("  On the next login, you will create a new Owner account.")
            return True
        elif choice == "5":
            backups = list_backups(svc)
            if not backups:
                print("  There are no backups in the backups folder.")
                continue
            print("  Available backups (newest first):")
            for index, path in enumerate(backups, 1):
                print(f"   {index}. {path.name}")
            raw = prompt("Backup number to restore (blank to cancel)")
            if not raw:
                continue
            if not raw.isdigit() or not 1 <= int(raw) <= len(backups):
                print("  Invalid backup selection.")
                continue
            selected = backups[int(raw) - 1]
            print(f"  Restoring {selected.name} REPLACES all current database tables and accounts.")
            if prompt("Type RESTORE to confirm") != "RESTORE":
                print("  Restore cancelled.")
                continue
            _owner_recheck(svc, user)
            safety = restore_database(svc, user["userID"], selected)
            print(f"  Database restored. Backup of the just-replaced state: {safety}")
            print("  Returning to login. Use the credentials from the restored database.")
            return True
        else:
            print("  Invalid selection.")
        input("\nPress Enter to continue...")


def profile_menu(svc: ProfileService, user: dict) -> None:
    """View and optionally edit the signed-in user's profile."""
    try:
        profile = svc.viewProfile(user['userID'])
    except ProfileNotFoundError as exc:
        print(f"  {exc}")
        return
    while True:
        heading('PROFILE MANAGEMENT | My Profile')
        print(f"  Profile ID:    {profile.profile_id}")
        print(f"  Username:      {profile.username} (read-only)")
        print(f"  Role:          {profile.role} (read-only)")
        print(f"  Email:         {profile.email or 'Not provided'}")
        print(f"  Name:          {profile.name}")
        print(f"  Phone number:  {profile.phone_number or 'Not provided'}")
        print(f"  Date of birth: {profile.date_of_birth or 'Not provided'}")
        if not confirm('Would you like to update your profile?'):
            return  # view-only happy path: no database write
        print("  Press Enter to keep a field, or type '-' to clear email/phone/date of birth.")
        changes = {}
        for key, label, original in (
            ('name', 'Name', profile.name),
            ('email', 'Email address', profile.email),
            ('phoneNumber', 'Phone number', profile.phone_number),
            ('dateOfBirth', 'Date of birth (YYYY-MM-DD)',
             profile.date_of_birth.isoformat() if profile.date_of_birth else None),
        ):
            typed = input(f"{label} [{original or 'Not provided'}]: ").strip()
            if typed:
                changes[key] = '' if typed == '-' else typed
        if not changes:
            print('  Nothing changed. The profile remains unchanged.')
            return
        try:
            profile.validateChanges(changes)
        except ProfileError as exc:
            print(f'  Please correct the information: {exc}')
            continue  # exceptional flow 5A.4A: display error and retry
        if not confirm('Save these changes?'):
            print('  Update cancelled. Unsaved changes were discarded.')
            return  # exceptional flow 5A.3A
        profile = svc.updateProfile(user['userID'], changes, expected_version=profile.version)
        user['name'] = profile.name  # menu heading uses shared User.name
        user['email'] = profile.email
        print('  Profile successfully updated and saved.')
        return


def employees_menu(svc: InventoryService, user: dict) -> None:
    """Option 15: owner-only CRUD-style management of shared user accounts."""
    admin = UserManagementService(svc.db_path)
    actor_id = user['userID']  # passed from the authenticated login
    while True:
        heading('USER MANAGEMENT | Owner only')
        table(admin.list_accounts(actor_id), [('userID', 'User ID'), ('name', 'Name'),
                                               ('username', 'Username'), ('role', 'Role'),
                                               ('customerID', 'Customer ID'),
                                               ('status', 'Status')])
        print("""
   1. View user details              5. Reset user's password
   2. Create new user                6. Disable / enable user
   3. Edit user information          7. Delete user (if no linked records)
   4. Change user's role             0. Return to main menu
""")
        choice = prompt('Select user management option')
        if choice == '0':
            return
        try:
            if choice == '1':
                uid = ask_id('User ID')
                details = admin.get_account(actor_id, uid)
                heading(f'Account #{uid} | {details["username"]}')
                print(f"  Name:          {details['name']}")
                print(f"  Username:      {details['username']}")
                print(f"  Role:          {details['role']}")
                print(f"  Customer ID:   {details['customerID']}")
                print(f"  Status:        {'Active' if details['accountActive'] else 'Inactive'}")
                print(f"  Email:         {details['email'] or 'Not provided'}")
                print(f"  Phone:         {details['phoneNumber'] or 'Not provided'}")
                print(f"  Date of birth: {details['dateOfBirth'] or 'Not provided'}")
            elif choice == '2':
                roles = {'e': 'Employee', 'o': 'Owner', 'c': 'Customer'}
                selection = (prompt('Role: [e] Employee, [o] Owner or [c] Customer') or 'e').lower()
                if selection not in roles:
                    print('  Invalid role; no account created.')
                    continue
                role = roles[selection]
                if role == 'Owner' and not confirm('Allow another user Owner-level access to accounts and backups?'):
                    print('  Cancelled.')
                    continue
                name = prompt('Name')
                username = prompt('Username')
                email = prompt('Email address (optional)')
                phone_number = prompt('Phone number (optional)')
                date_of_birth = prompt('Date of birth (YYYY-MM-DD, optional)')
                pw = getpass('Password (8+ characters): ')
                pw2 = getpass('Repeat password: ')
                if pw != pw2:
                    raise InventoryError('Passwords do not match. No account was created.')
                new_id = admin.create_account(actor_id, name, username, pw, role,
                                              email=email, phone_number=phone_number,
                                              date_of_birth=date_of_birth)
                print(f'  {role} account #{new_id} created successfully.')
            elif choice == '3':
                uid = ask_id('User ID to edit')
                details = admin.get_account(actor_id, uid)
                print("  Press Enter to keep an existing value; type '-' to clear email, phone or birth date.")
                changes = {}
                for key, label, original in (
                    ('name', 'Name', details['name']),
                    ('username', 'Username', details['username']),
                    ('email', 'Email address', details['email']),
                    ('phoneNumber', 'Phone number', details['phoneNumber']),
                    ('dateOfBirth', 'Date of birth (YYYY-MM-DD)', details['dateOfBirth']),
                ):
                    typed = input(f"{label} [{original or 'Not provided'}]: ").strip()
                    if typed:
                        changes[key] = '' if typed == '-' else typed
                if not changes:
                    print('  No changes made.')
                    continue
                if not confirm('Save the edited information?'):
                    print('  Cancelled; nothing was saved.')
                    continue
                updated = admin.edit_account(actor_id, uid, changes)
                if uid == actor_id:
                    user['name'], user['username'], user['email'] = updated['name'], updated['username'], updated['email']
                print('  Account and profile updated successfully.')
            elif choice == '4':
                uid = ask_id('User ID to change role')
                details = admin.get_account(actor_id, uid)
                roles = {'e': 'Employee', 'o': 'Owner', 'c': 'Customer'}
                selection = prompt('New role: [e] Employee, [o] Owner or [c] Customer').lower()
                if selection not in roles:
                    print('  Invalid role; no changes made.')
                    continue
                role = roles[selection]
                if role == 'Owner':
                    print('  WARNING: This grants full account and database management access.')
                if not confirm(f"Change {details['username']} from {details['role']} to {role}?"):
                    print('  Cancelled.')
                    continue
                admin.change_role(actor_id, uid, role)
                print('  User role updated.')
            elif choice == '5':
                uid = ask_id('User ID for password reset')
                details = admin.get_account(actor_id, uid)
                print(f"  Resetting password for {details['username']} (#{uid}).")
                _owner_recheck(svc, user)
                pw = getpass('New password (8+ characters): ')
                pw2 = getpass('Repeat new password: ')
                if pw != pw2:
                    raise InventoryError('Passwords do not match. Nothing was changed.')
                admin.reset_password(actor_id, uid, pw)
                print('  Password changed; the user can log in with the new password.')
            elif choice == '6':
                uid = ask_id('User ID to disable / enable')
                details = admin.get_account(actor_id, uid)
                enable = not bool(details['accountActive'])
                action = 'Enable' if enable else 'Disable'
                if not confirm(f"{action} login for {details['username']} (#{uid})?"):
                    print('  Cancelled.')
                    continue
                admin.set_active(actor_id, uid, enable)
                print(f'  User account {"enabled" if enable else "inactive"}. Historical records retained.')
            elif choice == '7':
                uid = ask_id('User ID to permanently delete')
                details = admin.get_account(actor_id, uid)
                print(f"  WARNING: Delete {details['username']} (#{uid}) and their profile permanently.")
                print('  Accounts linked to orders, inventory or other business records CANNOT be deleted.')
                if prompt('Type DELETE to confirm') != 'DELETE':
                    print('  Cancelled.')
                    continue
                _owner_recheck(svc, user)
                admin.delete_account(actor_id, uid)
                print('  User and profile deleted.')
            else:
                print('  Invalid selection. Choose 0–7.')
        except (InventoryError, ProfileError, LoyaltyError, sqlite3.Error, OSError) as exc:
            print(f'  Could not complete user management action: {exc}')
            if isinstance(exc, sqlite3.IntegrityError):
                print('  This account is referenced elsewhere; consider disabling it instead.')

def accounting_table(ledger: AccountingLedger) -> None:
    heading("Accounting Transactions")
    rows = ledger.getTransactions()
    if not rows:
        print("  No accounting transactions yet. Use option 3 to add one.")
        return
    table(rows, [
        ("transactionID", "ID"), ("transactionDate", "Date"),
        ("transactionType", "Type"), ("description", "Description"),
        ("reference", "Reference"), ("amount", "Amount"), ("source", "Source"),
    ])


def accounting_summary(ledger: AccountingLedger) -> None:
    dashboard = ledger.dashboard()
    heading("Accounting Dashboard and Summary")
    summary = dashboard["summary"]
    print(f"  Total sales:          ${summary['totalSales']:,.2f}")
    print(f"  Total purchases:      ${summary['totalPurchases']:,.2f}")
    print(f"  Total expenses:       ${summary['totalExpenses']:,.2f}")
    print(f"  Inventory adjustments: ${summary['totalAdjustments']:,.2f}")
    print(f"  Balance (sales - purchases - expenses): ${summary['balance']:,.2f}")
    print(f"  Flagged discrepancies: {len(dashboard['discrepancies'])}")
    if not dashboard["transactions"]:
        print("  No transactions have been recorded yet.")
    if dashboard["discrepancies"]:
        print("\n  Flagged items:")
        table(dashboard["discrepancies"], [
            ("discrepancyID", "ID"), ("transactionID", "Transaction"),
            ("description", "Description"), ("amount", "Amount"), ("status", "Status"),
        ])
    print("\n  Recent accounting transactions:")
    table(dashboard["transactions"][:10], [
        ("transactionID", "ID"), ("transactionDate", "Date"),
        ("transactionType", "Type"), ("description", "Description"),
        ("reference", "Reference"), ("amount", "Amount"), ("source", "Source"),
    ])
    print("\n  Reconciliation log:")
    table(dashboard["reconciliationLog"], [
        ("reconciliationID", "Run ID"), ("reconciledAt", "Date/time"),
        ("transactionCount", "Transactions"), ("flaggedCount", "Flagged"),
        ("result", "Result"),
    ])


def accounting_entry_fields(existing: dict | None = None, *, requires_positive: bool = False) -> AccountingTransaction | None:
    editing = existing is not None
    existing = existing or {}
    print("  Transaction types:")
    for number, kind in enumerate(TRANSACTION_TYPES, 1):
        print(f"    [{number}] {kind}")
    while True:
        if editing:
            raw_type = prompt("Transaction type (number or name)", existing["transactionType"])
        else:
            raw_type = prompt("Transaction type (number or name; blank to cancel)")
            if not raw_type:
                return None
        # Accept 1-4 or a case-insensitive name; always store the canonical value.
        match = (TRANSACTION_TYPES[int(raw_type) - 1]
                 if raw_type in {"1", "2", "3", "4"}
                 else next((kind for kind in TRANSACTION_TYPES
                            if kind.casefold() == raw_type.casefold()), None))
        if match:
            break
        print("  Select 1-4 or enter a displayed transaction type name.")
    transaction_date = prompt("Transaction date (YYYY-MM-DD)", existing.get("transactionDate", date.today().isoformat()))
    description = prompt("Description", existing.get("description", ""))
    reference = prompt("Reference / invoice number (optional)", existing.get("reference", ""))
    amount = ask_number("Amount", allow_zero=not requires_positive,
                        default=float(existing["amount"]) if editing else None)
    return AccountingTransaction(
        transactionID=existing.get("transactionID"),
        transactionType=match,
        transactionDate=transaction_date,
        description=description,
        reference=reference,
        amount=amount,
    )


def accounting_add(ledger: AccountingLedger) -> None:
    heading("Add Accounting Entry")
    entry = accounting_entry_fields(requires_positive=ledger.legacy_payroll_schema)
    if entry is None:
        print("  Cancelled. Nothing was saved.")
        return
    entry.validateTransaction()
    if not confirm(
        f"Save {entry.transactionType} of ${entry.amount:,.2f} dated {entry.transactionDate}?",
        True,
    ):
        print("  Cancelled. Nothing was saved.")
        return
    transaction_id = ledger.addTransaction(entry)
    print(f"  Transaction #{transaction_id} saved to the Accounting Ledger.")
    # Refresh the totals and duplicate-reference indicators after saving.
    accounting_summary(ledger)


def accounting_update(ledger: AccountingLedger) -> None:
    heading("Update Accounting Entry")
    rows = ledger.getTransactions()
    if not rows:
        print("  No entries to update. Add a transaction using option 3 first.")
        return
    accounting_table(ledger)
    while True:
        transaction_id = ask_id("Transaction ID to update (blank to return)", optional=True)
        if transaction_id is None:
            print("  Returning without changes.")
            return
        matching = next((row for row in rows if row["transactionID"] == transaction_id), None)
        if matching:
            break
        print(f"  Transaction #{transaction_id} was not found. Choose an ID in the list or leave it blank.")
    if matching.get('sourceType'):
        print(f"  Transaction #{transaction_id} was posted by {matching['source']}. "
              "Edit the originating order, payroll, or invoice workflow instead. "
              "Automatically posted entries cannot be edited manually.")
        return
    entry = accounting_entry_fields(matching, requires_positive=ledger.legacy_payroll_schema)
    if confirm(f"Save changes to transaction #{transaction_id}?", True):
        ledger.updateTransaction(entry)
        print("  Transaction updated.")
        accounting_summary(ledger)
    else:
        print("  Cancelled. No changes were made.")


def accounting_reconcile(ledger: AccountingLedger) -> None:
    heading("Reconciliation Results")
    result = ledger.reconcile_with_report()
    print(f"  Transactions checked:           {result['transactionCount']}")
    print(f"  Repeated-reference groups:      {result['duplicateReferenceGroups']}")
    print(f"  New discrepancy flags:          {result['newFlags']}")
    print(f"  Old flags cleared after fixes:  {result['clearedFlags']}")
    print(f"  Flags still needing review:     {result['flaggedCount']}")
    print(f"  Check saved as log #{result['reconciliationID']}.")
    if result["transactionCount"] == 0:
        print("  No accounting transactions to check yet. Nothing was flagged.")
    elif result["newFlags"] == 0 and result["clearedFlags"] == 0:
        print("  No new issues were found and no existing flags needed clearing.")
    if result["flaggedCount"]:
        print("  Review outstanding flags using option 6; they do not block saving transactions.")


def accounting_review_discrepancies(ledger: AccountingLedger) -> None:
    heading("Review Flagged Discrepancies")
    ledger.reconcile()
    while True:
        flagged = ledger.getDiscrepancies("Flagged")
        if not flagged:
            print("  No flagged discrepancies to resolve. Use option 5 to check the ledger.")
            return
        table(flagged, [
            ("discrepancyID", "ID"), ("transactionID", "Transaction"),
            ("description", "Description"), ("amount", "Amount"), ("status", "Status"),
        ])
        discrepancy_id = ask_id("Discrepancy ID to resolve (blank to return)", optional=True)
        if discrepancy_id is None:
            return
        if not any(row["discrepancyID"] == discrepancy_id for row in flagged):
            print(f"  Flag #{discrepancy_id} is not open. Choose an ID displayed above or leave blank.")
            continue
        if confirm(f"Mark discrepancy #{discrepancy_id} as resolved?"):
            ledger.resolveDiscrepancy(discrepancy_id)
            print(f"  Discrepancy #{discrepancy_id} marked Resolved. The transaction itself was not changed.")
        else:
            print("  No change made.")


def accounting_entry_help() -> None:
    heading("Accounting Transaction Entry Help")
    print("""
  A transaction is one financial event recorded in the shop's ledger.

  1. Transaction type (required)
     [1] Sale                 Money received from a customer.
     [2] Purchase             Ingredients or supplies bought for the shop.
     [3] Expense              Other costs, such as rent or packaging.
     [4] Inventory Adjustment A value recorded for an inventory correction.
     You can enter either its number (1-4) or name, ignoring case.
     Blank at the beginning of a NEW entry cancels without saving.

  2. Transaction date (required)
     Enter YYYY-MM-DD, for example 2026-10-15. Future dates are rejected.

  3. Description (required)
     Give a short, meaningful explanation. Example: "October rice purchase".

  4. Reference / invoice number (optional but recommended)
     Use the receipt, invoice, or internal reference number. Reusing the same
     non-empty reference on multiple transactions triggers a discrepancy flag
     so the Owner can review it; it is not automatically deleted.

  5. Amount (required)
     Enter a number such as 125 or 125.50. Negative values and non-numbers
     are rejected. Inventory adjustments are shown separately in the summary.
     On a database originally created by payroll, amounts must be above zero.

  Reconciliation (option 5)
     Checks ledger entries for reused non-empty references, records new flags,
     clears outdated flags after a duplicate is corrected, and logs the check.
     It does NOT compare to bank statements or automatically fix transactions.
     Option 6 lets the Owner review and manually resolve flagged items.

  Leaving an option
     Options 4 and 6 accept a blank ID to return. A result stays on screen
     until you press Enter to go back to the Accounting Ledger menu.

  Historical transactions (option 8)
     Lists previously completed shop orders not yet linked to a Sale entry.
     Review each one before importing if manual sales already exist, to avoid
     counting the same revenue twice. Leave the Order ID blank to return.

  Automatic postings
     Completed orders post a Sale (net of loyalty discounts); paid payrolls
     post an Expense; supplier deliveries post a Purchase when an invoice amount
     is entered. Quantity-only stock changes carry no accounting dollar value.
     Linked automatic entries are read-only here to protect source records.
     No fictional financial entries are added automatically on first use.
""")


def accounting_sync_historical(ledger: AccountingLedger) -> None:
    heading('Review Historical Order Sales')
    pending = ledger.pending_completed_orders()
    if not pending:
        print('  All qualifying completed orders are already linked to accounting, '
              'or have a zero-dollar net total. Nothing to import.')
        return
    print('  These completed orders have no source-linked Sale entry:')
    table(pending, [('orderID', 'Order ID'), ('orderDate', 'Date'),
                    ('totalAmount', 'Original total'), ('paidAmount', 'Net Sale')])
    manual = ledger.manual_sale_count()
    if manual:
        print(f'  WARNING: There are {manual} manual Sale entries already in the ledger.')
        print('  Some may represent these same orders. Review each order against the '
              'manual entries before importing to avoid counting revenue twice.')
    print('  Select individual Order IDs to link; leave the ID blank when finished.')
    while True:
        order_id = ask_id('Completed Order ID to import (blank to return)', optional=True)
        if order_id is None:
            return
        match = next((row for row in pending if row['orderID'] == order_id), None)
        if match is None:
            print('  That order is not in the pending list. Choose an ID shown above or leave blank.')
            continue
        if not confirm(f"Post order #{order_id} as a Sale of ${match['paidAmount']:,.2f}?", False):
            print('  Skipped; no entry created.')
            continue
        count = ledger.sync_completed_orders(allow_with_manual_sales=True, order_ids={order_id})
        print('  Sale posted.' if count else '  No new Sale was necessary.')
        pending = [row for row in pending if row['orderID'] != order_id]
        if not pending:
            print('  All listed orders have now been reviewed.')
            return


def accounting_menu(user: dict, db_path=None) -> None:
    if user.get("role") != "Owner":
        print("  Accounting is available to Owners only.")
        return
    try:
        ledger = AccountingLedger(db_path)
        imported = ledger.sync_completed_orders()
    except (AccountingError, sqlite3.Error, OSError) as exc:
        print(f"  Could not open the Accounting Ledger: {exc}")
        print("  Check that the database file is accessible and compatible.")
        return
    if imported:
        print(f"  Added {imported} previously completed order sales to the ledger. "
              "Existing financial entries were preserved.")
    elif ledger.manual_sale_count() and ledger.pending_completed_orders():
        print('  Historical completed orders were not imported automatically because '
              'manual Sale entries already exist. Use accounting option 8 to '
              'review and import individual orders without double-counting.')
    amount_rule = ("greater than 0 (payroll-format database)"
                   if ledger.legacy_payroll_schema else ">= 0")
    while True:
        heading("Accounting Ledger")
        print(f"""
   1. Open accounting summary / dashboard
   2. View all accounting transactions
   3. Add a new accounting transaction
   4. Update an existing transaction
   5. Reconcile ledger / check discrepancies
   6. Review or resolve flagged discrepancies
   7. Transaction entry help
   8. Review/import historical completed order sales
   0. Return to main menu

   Completed orders and paid payrolls post automatically. Supplier deliveries
   post Purchases when an invoice amount is supplied (main menu option 14).

   Required for a new transaction:
     - Type: [1] Sale, [2] Purchase, [3] Expense, [4] Inventory Adjustment
     - Date: YYYY-MM-DD; cannot be a future date
     - Description: required, e.g. "Rice and nori purchase"
     - Amount: numeric amount {amount_rule} (dollars, e.g. 125.50)
     - Reference/invoice number: optional, but duplicate references are flagged
""")
        selection = prompt("Select an option")
        if selection == "0":
            return
        actions = {
            "1": lambda: accounting_summary(ledger),
            "2": lambda: accounting_table(ledger),
            "3": lambda: accounting_add(ledger),
            "4": lambda: accounting_update(ledger),
            "5": lambda: accounting_reconcile(ledger),
            "6": lambda: accounting_review_discrepancies(ledger),
            "7": lambda: accounting_entry_help(),
            "8": lambda: accounting_sync_historical(ledger),
        }
        action = actions.get(selection)
        if action is None:
            print("  Invalid selection. Choose 0-8 from the Accounting Ledger menu.")
            input("\nPress Enter to return to the Accounting Ledger menu...")
            continue
        try:
            action()
        except AccountingError as exc:
            print(f"  Not saved: {exc}")
        except (sqlite3.Error, OSError) as exc:
            print(f"  Database action could not be completed: {exc}")
            print("  Check that the database is writable and its tables are compatible.")
        input("\nPress Enter to return to the Accounting Ledger menu...")


def loyalty_customer_menu(svc: LoyaltyService, user: dict) -> None:
    """Allow a customer to access only their own loyalty account."""
    svc.ensure_sample_rewards()  # Example CAD discounts, loaded on first loyalty visit.
    print(f'  Earn {svc.points_per_dollar} points per $1 CAD of eligible spending.')
    customer_id = svc.customer_id_for_user(user['userID'])
    try:
        details = svc.view_loyalty_details(customer_id)
    except AccountNotFoundError:
        heading('Join the Loyalty Program')
        if not confirm('You are not enrolled. Join now?'):
            return
        svc.enroll_existing_customer(user['userID'], user['userID'])
        details = svc.view_loyalty_details(customer_id)
    _show_loyalty_details(details)


def _show_loyalty_details(details: dict) -> None:
    account = details['account']
    heading(f"Loyalty | {account['name']} | Customer #{account['customerID']}")
    print(f"  Current balance: {account['pointsBalance']} points")
    print(f"  Account status: {account['status']}")
    print('\n  Available rewards:')
    table(details['rewards'], [('rewardID', 'Reward ID'), ('name', 'Name'),
         ('pointsCost', 'Cost in points'), ('discountAmount', 'CAD off'),
         ('affordable', 'Affordable')])
    print('\n  Transaction history:')
    table(details['transactions'], [('loyaltyTransactionID', 'Loyalty ID'),
          ('orderID', 'Order'), ('pointsEarned', 'Earned'),
          ('pointsRedeemed', 'Used'), ('balanceAfter', 'Balance'),
          ('rewardName', 'Reward'), ('createdAt', 'Date')])


def loyalty_staff_menu(svc: LoyaltyService, user: dict) -> None:
    """Loyalty administration for staff, with Owner-only controls where required."""
    svc.ensure_sample_rewards()  # Show built-in reward examples without Owner setup.
    while True:
        heading('Loyalty Program | Staff')
        print(f'  Earn {svc.points_per_dollar} points per $1 CAD of eligible spending.')
        print('''  1. Register new walk-in customer
  2. Enroll an existing Customer user
  3. Find customer by email/phone
  4. View balance, available rewards, and history
  5. Record loyalty for a completed customer order
  6. List rewards
  7. Configure rewards (Owner only)
  8. Suspend/reactivate loyalty account (Owner only)
  9. List all Customer users (with enrollment status)''')
        if user['role']=='Owner':
            print('  10. View loyalty report')
        print('  0. Back to main menu')
        choice = prompt('Select an option')
        if choice == '0':
            return
        try:
            if choice == '1':
                print('  Creates a Customer/Profile and an active login; at least one contact method is needed.')
                name = prompt('Customer name')
                email = prompt('Email (optional)')
                phone = prompt('Phone number (optional)')
                dob = prompt('Date of birth (YYYY-MM-DD, optional)')
                username = prompt('Username (blank to auto-generate walk-in username)')
                print('  Leave password blank to generate a unique temporary password.')
                pw = getpass('Password (8+ characters; blank = generated): ')
                if pw:
                    pw2 = getpass('Repeat password: ')
                    if pw != pw2:
                        raise LoyaltyError('Passwords do not match. Customer was not created.')
                if confirm('Register in the loyalty program?'):
                    result = svc.register(user['userID'], name,
                         email=email or None, phone_number=phone or None,
                         username=username or None, password=pw or None,
                         date_of_birth=dob or None)
                    print(f"  Registered. Customer ID: {result['customerID']}; "
                          f"User ID: {result['userID']}; current points: {result['pointsBalance']}")
                    print(f"  Login username: {result['username']}")
                    if not pw:
                        print(f"  Temporary password (shown only now): {result['initialPassword']}")
                        print('  Give this password privately to the customer; an Owner can reset it under 20 → 5.')
                    else:
                        print('  Customer can now sign in using the password entered above.')
            elif choice == '2':
                user_id = ask_id('Existing Customer User ID (blank to return)', optional=True)
                if user_id is None:
                    print('  Returning to the Loyalty Program menu; no changes made.')
                else:
                    result = svc.enroll_existing_customer(user_id, user['userID'])
                    print(f"  Loyalty account ready. Customer ID: {result['customerID']}")
            elif choice == '3':
                found = svc.find_customers(user['userID'], prompt('Exact email or phone'))
                table(found, [('customerID', 'Customer ID'), ('userID', 'User ID'),
                              ('name', 'Name'), ('email', 'Email'),
                              ('phoneNumber', 'Phone'), ('pointsBalance', 'Points')])
                print('  Blank points means the existing customer has not joined loyalty yet.')
            elif choice == '4':
                _show_loyalty_details(svc.view_loyalty_details(ask_account_user_id(svc,"'Customer User ID",'Customer')))
            elif choice == '5':
                customer_id = ask_account_user_id(svc,"'Customer User ID",'Customer')
                order_id = ask_id('Completed order ID')
                details = svc.retrieve_customer_account(customer_id)
                print(f"  Account verified: {details['name']}, "
                      f"{details['pointsBalance']} points available.")
                table(svc.display_available_rewards(customer_id),
                      [('rewardID', 'Reward ID'), ('name', 'Reward'),
                       ('pointsCost', 'Points'), ('discountAmount', 'CAD off'),
                       ('affordable', 'Affordable')])
                reward_id = ask_id('Reward ID (blank to earn/save points)', optional=True)
                amount = prompt('Eligible purchase amount (blank = full completed order)')
                quote = svc.preview_purchase(customer_id, order_id, reward_id=reward_id,
                                             eligible_amount=amount or None)
                print(f"  Order total: ${quote.purchase_amount:.2f} CAD; "
                      f"eligible: ${quote.eligible_amount:.2f} CAD")
                print(f"  Reward discount: ${quote.discount_amount:.2f} CAD; "
                      f"amount after discount: ${quote.final_amount:.2f} CAD")
                print(f"  Points: {quote.previous_balance} - {quote.points_redeemed} "
                      f"+ {quote.points_earned} = {quote.new_balance}")
                if confirm('Customer and employee confirm this loyalty action?'):
                    if reward_id is None:
                        result = svc.process_eligible_purchase(user['userID'], customer_id,
                                                               order_id, eligible_amount=amount or None)
                    else:
                        result = svc.processRedemption(user['userID'], customer_id,
                                                   order_id, reward_id,
                                                   eligible_amount=amount or None)
                    print('\n' + svc.generate_receipt(result['loyaltyTransactionID']))
                else:
                    print('  Cancelled. No loyalty changes were saved.')
            elif choice == '6':
                table(svc.rewards(active_only=False),
                      [('rewardID', 'Reward ID'), ('name', 'Reward'),
                       ('pointsCost', 'Points'), ('discountAmount', 'CAD off'),
                       ('isActive', 'Active')])
            elif choice == '7':
                if user['role'] != 'Owner':
                    raise LoyaltyError('Only an Owner can configure rewards.')
                action = prompt('Create reward (c), activate (a), deactivate (d)')
                if action == 'c':
                    name = prompt('Reward name')
                    points_cost = ask_id('Points required')
                    discount = prompt('Discount amount in CAD')
                    reward_id = svc.create_reward(user['userID'], name, points_cost, discount)
                    print(f'  Created Reward #{reward_id}.')
                elif action in ('a', 'd'):
                    svc.set_reward_active(user['userID'], ask_id('Reward ID'), action == 'a')
                    print('  Reward availability updated.')
                else:
                    print('  No changes made.')
            elif choice == '8':
                if user['role'] != 'Owner':
                    raise LoyaltyError('Only an Owner can change loyalty account status.')
                customer_id = ask_account_user_id(svc,"'Customer User ID",'Customer')
                desired = prompt('Suspend (s) or reactivate (a)').lower()
                if desired in ('s', 'a'):
                    svc.set_loyalty_account_status(user['userID'], customer_id,
                                                   'Suspended' if desired == 's' else 'Active')
                    print('  Loyalty account status updated.')
                else:
                    print('  No changes made.')
            elif choice == '9':
                table(svc.list_customers(user['userID']),
                      [('userID', 'User ID'), ('customerID', 'Customer ID'),
                       ('name', 'Name'), ('username', 'Username'),
                       ('userStatus', 'Login'), ('loyaltyStatus', 'Loyalty'),
                       ('pointsBalance', 'Points')])
                print('  Not enrolled? Use 5 → 2 with their User ID. Use User ID when linking orders.')
            elif choice == '10' and user['role']=='Owner':
                start = prompt('Start date (YYYY-MM-DD)')
                end = prompt('End date (YYYY-MM-DD)')
                report = svc.viewLoyaltyReports(user['userID'],start,end)
                print(f"  Customers with activity: {report['activeCustomers']:,}")
                print(f"  Points earned: {report['pointsEarned']:,} | Points redeemed: {report['pointsRedeemed']:,}")
                print(f"  Discounts applied: ${report['discounts']:,.2f} CAD")
                table(report['rewards'], [('rewardID','Reward ID'), ('name','Reward'), ('redemptions','Redemptions')])
            else:
                print('  Invalid selection.')
        except (LoyaltyError, sqlite3.Error) as exc:
            print(f'  Loyalty action not saved: {exc}')
            if isinstance(exc, sqlite3.Error):
                print('  The loyalty database change was rolled back. Retry later.')
        input('\nPress Enter to continue...')


def _show_employees(pay: PayrollService, actor_id: int) -> None:
    table([{'id': user_id_for_role(pay.db_path,e.employeeID,'Employee'), 'name': e.name, 'rate': f'${e.getHourlyRate():,.2f}/h'
            if e.getHourlyRate() else 'NOT SET'} for e in sorted(pay.employees(actor_id),key=lambda e:user_id_for_role(pay.db_path,e.employeeID,'Employee'))],
          [('id', 'User ID'), ('name', 'Name'), ('rate', 'Hourly rate')])


def _show_payroll(pay: PayrollService, actor_id: int, payroll: Payroll) -> None:
    employees = {e.employeeID: e for e in pay.employees(actor_id)}
    print(f"  Payroll #{payroll.payrollID} | pay date {payroll.payDate} | {payroll.status}")
    table([{'id': user_id_for_role(pay.db_path,e.employeeID,'Employee'),
            'name': employees[e.employeeID].name if e.employeeID in employees else '(inactive)',
            'rate': (f'${employees[e.employeeID].getHourlyRate():,.2f}/h'
                     if employees[e.employeeID].getHourlyRate() else 'NOT SET')
                    if e.employeeID in employees else 'N/A',
            'hours': e.hoursWorked, 'ot': e.overtimeHours,
            'ded': '-' if e.deductions is None else f'${e.deductions:,.2f}',
            'net': '-' if e.netPay is None else f'${e.netPay:,.2f}'} for e in payroll.entries],
          [('id', 'User ID'), ('name', 'Name'), ('rate', 'Hourly rate'),
           ('hours', 'Hours'), ('ot', 'Overtime'),
           ('ded', 'Deductions'), ('net', 'Net pay')])
    if not payroll.entries:
        print('  No employees on this payroll yet. Use option 2 to enter hours.')
    elif payroll.status == 'Draft':
        if any(e.employeeID not in employees for e in payroll.entries):
            print('  An employee on this draft is inactive. Enable their Employee '
                  'account in main menu option 20, or remove them with payroll option 8.')
        if any(e.employeeID in employees and not employees[e.employeeID].getHourlyRate()
               for e in payroll.entries):
            print('  An employee has no hourly rate. Set it with option 7 before calculating.')
    if payroll.status != 'Draft':
        print('  Hourly rates shown are current rates, not a historical rate record.')
    if payroll.entries and all(e.netPay is not None for e in payroll.entries):
        print(f"\n  Total payroll cost (net pay + deductions): ${payroll.totalAmount:,.2f}")
    elif payroll.status == 'Draft':
        print("\n  Not calculated yet. Use option 3 to validate and calculate.")


def _select_payroll(pay: PayrollService, actor_id: int,
                    allowed_statuses: tuple[str, ...] | None = None) -> Payroll | None:
    """Check the selected run immediately; blank ID always returns to the submenu."""
    if not pay.payrolls(actor_id):
        print('  No payrolls exist yet. Use option 1 to open a payroll first.')
        return None
    while True:
        payroll_id = ask_id('Payroll ID (blank to return)', optional=True)
        if payroll_id is None:
            return None
        try:
            payroll = pay.get_payroll(actor_id, payroll_id)
        except PayrollError as exc:
            print(f'  {exc} Select an existing payroll ID, or leave blank to return.')
            continue
        if allowed_statuses and payroll.status not in allowed_statuses:
            if allowed_statuses == ('Draft',):
                print(f'  Payroll #{payroll_id} is {payroll.status}. Only Draft payrolls can '
                      'be changed or recalculated.')
            elif allowed_statuses == ('Approved',):
                print(f'  Payroll #{payroll_id} is {payroll.status}. To record payment, '
                      'enter hours (2), calculate (3) and approve (4) first. '
                      'A Paid payroll has already been recorded.')
            else:
                print(f'  Payroll #{payroll_id} is {payroll.status}. Pay stubs become '
                      'available after calculation (3) and approval (4).')
            print('  Choose another payroll ID, or leave blank to return.')
            continue
        return payroll


def payroll_menu(svc: InventoryService, user: dict) -> None:
    """Owner-only payroll management menu."""
    if user['role'] != 'Owner':
        print("  Payroll is available to Owners only.")
        return
    pay = PayrollService(svc.db_path)
    actor = user['userID']
    while True:
        heading('PAYROLL | Owner only')
        runs = pay.payrolls(actor)
        for run in runs:
            run['total'] = f"${run['totalAmount']:,.2f}" if run['totalAmount'] else '-'
        table(runs, [('payrollID', 'ID'), ('payDate', 'Pay date'), ('status', 'Status'),
                     ('employees', 'Employees'), ('total', 'Total cost')])
        print(f"""
   1. Open payroll for a pay date        5. Record payment and payroll expense
   2. Enter or correct employee hours    6. View pay stubs
   3. Validate, calculate and review     7. Set employee hourly rate
   4. Approve payroll                    8. Remove employee from a draft payroll
                                         0. Return to main menu
  Pay rules: overtime x{OVERTIME_MULTIPLIER}, flat {int(DEDUCTION_RATE * 100)}% deductions (simplified).
""")
        choice = prompt('Select payroll option')
        try:
            if choice == '0':
                return
            if choice == '1':
                pay_date = prompt('Pay date (YYYY-MM-DD; blank to cancel)')
                if not pay_date:
                    print('  Cancelled; no payroll opened.')
                    continue
                if confirm(f'Open a new payroll for {pay_date}?', True):
                    print(f"  Payroll #{pay.open_payroll(actor, pay_date)} opened as Draft.")
            elif choice == '2':
                payroll = _select_payroll(pay, actor, ('Draft',))
                if payroll is None:
                    continue
                _show_payroll(pay, actor, payroll)
                employees = {e.employeeID: e for e in pay.employees(actor)}
                if not employees:
                    print('  No active employees. Use main menu option 20 to create or '
                          'enable an Employee account first.')
                    continue
                print('\n  Active employees available to add or update:')
                _show_employees(pay, actor)
                print("  Enter an employee ID to add/correct hours; blank returns to payroll.")
                while True:
                    employee_id = ask_account_user_id(pay,"'Employee User ID (blank to finish)",'Employee', optional=True)
                    if employee_id is None:
                        break
                    if employee_id not in employees:
                        print(f'  Employee #{employee_id} is not active or does not exist. '
                              'Choose an ID from the active employee list.')
                        continue
                    hours = ask_number('Regular hours worked (blank to cancel this employee)',
                                       allow_zero=True, optional=True)
                    if hours is None:
                        print('  No changes saved for this employee.')
                        continue
                    overtime = ask_number('Overtime hours', allow_zero=True, default=0)
                    try:
                        pay.enter_hours(actor, payroll.payrollID, employee_id, hours, overtime)
                    except PayrollError as exc:
                        print(f'  Hours not saved: {exc}')
                        continue
                    print('  Hours saved. Updated payroll draft:')
                    _show_payroll(pay, actor, pay.get_payroll(actor, payroll.payrollID))
                    if not employees[employee_id].getHourlyRate():
                        print('  This employee has no hourly rate. Use option 7 before '
                              'calculating payroll.')
            elif choice == '3':
                payroll = _select_payroll(pay, actor, ('Draft',))
                if payroll is None:
                    continue
                problems = pay.check_hours(actor, payroll.payrollID)
                if problems:
                    print('  These hours need correcting before pay can be calculated:')
                    for problem in problems:
                        print(f'   - {problem}')
                    print('  Use option 2 to correct hours, 7 to set a rate or 8 to remove someone.')
                else:
                    _show_payroll(pay, actor, pay.calculate(actor, payroll.payrollID))
            elif choice == '4':
                payroll = _select_payroll(pay, actor, ('Draft',))
                if payroll is None:
                    continue
                _show_payroll(pay, actor, payroll)
                if not payroll.entries or any(e.netPay is None for e in payroll.entries):
                    print('  Not ready for approval. Enter/correct hours (2), set missing '
                          'rates (7), then validate and calculate (3) first.')
                    continue
                if confirm('Approve this payroll summary?'):
                    pay.approvePayroll(actor, payroll.payrollID)
                    print('  Payroll approved. Pay stubs are now available (option 6).')
                else:
                    print('  Not approved. Correct the hours (2) or rates (7), then recalculate (3).')
            elif choice == '5':
                payroll = _select_payroll(pay, actor, ('Approved',))
                if payroll is None:
                    continue
                _show_payroll(pay, actor, payroll)
                if confirm('Have these employees been paid? This records the expense and cannot be undone'):
                    transaction_id = pay.record_expense(actor, payroll.payrollID)
                    print(f'  Payroll marked Paid. Expense posted to the Accounting Ledger '
                          f'as transaction #{transaction_id}.')
            elif choice == '6':
                payroll = _select_payroll(pay, actor, ('Approved', 'Paid'))
                if payroll is None:
                    continue
                for stub in pay.pay_stubs(actor, payroll.payrollID):
                    print('\n' + stub + '\n' + '-' * 45)
            elif choice == '7':
                employees = pay.employees(actor)
                if not employees:
                    print('  No active employees. Use main menu option 20 to create or '
                          'enable an Employee account first.')
                    continue
                _show_employees(pay, actor)
                employee_ids = {e.employeeID for e in employees}
                while True:
                    employee_id = ask_account_user_id(pay,"'Employee User ID (blank to finish)",'Employee', optional=True)
                    if employee_id is None:
                        break
                    if employee_id not in employee_ids:
                        print(f'  Employee #{employee_id} is not active or does not exist. '
                              'Choose an ID from the employee list.')
                        continue
                    rate = ask_number('New hourly rate ($; blank to cancel employee)', optional=True)
                    if rate is None:
                        print('  No changes saved for this employee.')
                        continue
                    try:
                        employee = pay.set_hourly_rate(actor, employee_id, rate)
                    except PayrollError as exc:
                        print(f'  Rate not saved: {exc}')
                        continue
                    print(f"  {employee.name}'s rate is now ${employee.getHourlyRate():,.2f}/h. "
                          "Draft payrolls that include them must be recalculated.")
                    employees = pay.employees(actor)
                    employee_ids = {e.employeeID for e in employees}
                    _show_employees(pay, actor)
            elif choice == '8':
                payroll = _select_payroll(pay, actor, ('Draft',))
                if payroll is None:
                    continue
                _show_payroll(pay, actor, payroll)
                while payroll.entries:
                    employee_id = ask_account_user_id(pay,"'Employee User ID to remove (blank to finish)",'Employee', optional=True)
                    if employee_id is None:
                        break
                    if employee_id not in {e.employeeID for e in payroll.entries}:
                        print(f'  Employee #{employee_id} is not on this payroll. '
                              'Choose an ID from the draft above.')
                        continue
                    if not confirm('Remove this employee from the draft payroll?'):
                        print('  Not removed.')
                        continue
                    try:
                        pay.remove_employee(actor, payroll.payrollID, employee_id)
                    except PayrollError as exc:
                        print(f'  Not removed: {exc}')
                        continue
                    print('  Removed. Updated payroll draft:')
                    payroll = pay.get_payroll(actor, payroll.payrollID)
                    _show_payroll(pay, actor, payroll)
            else:
                print('  Invalid selection.')
                continue
        except (PayrollError, sqlite3.Error) as exc:
            print(f'\n  Not saved: {exc}')
        input('\nPress Enter to continue...')

def _display_feedback(records: list[Feedback]) -> None:
    """Show complete feedback comments without truncating multiline messages."""
    if not records:
        print('  No feedback has been submitted yet.')
        return
    for record in records:
        customer_label = f'Customer #{record.customerID}'
        if record.customerName:
            customer_label += f' — {record.customerName}'
        if record.customerUsername:
            customer_label += f' ({record.customerUsername})'
        print(f'\n  Feedback #{record.feedbackID} | {customer_label} | '
              f'{record.submissionDate} | {record.status}')
        if record.rating is not None:
            print(f'  Rating: {record.rating}/5')
        for line in record.feedbackText.splitlines():
            print(f'  {line}')


def _feedback_review_id() -> int | None:
    """Read a feedback ID; zero or an empty response returns to the feedback menu."""
    while True:
        raw = prompt('Feedback ID to mark reviewed (0 or Enter to go back)')
        if raw in ('', '0'):
            return None
        try:
            feedback_id = int(raw)
            if feedback_id > 0:
                return feedback_id
        except ValueError:
            pass
        print('  Enter a positive whole-number Feedback ID, or 0 / Enter to go back.')


def feedback_menu(svc: FeedbackService, user: dict) -> None:
    """Feedback submission and review using the signed-in shop account."""
    while True:
        role = user['role']
        if role == 'Customer':
            heading('FEEDBACK SYSTEM | Customer')
            print('  1. Submit feedback    2. View my submissions    0. Back')
        elif role in ('Employee', 'Owner'):
            heading('FEEDBACK SYSTEM | Employee / Owner')
            print('  1. View customer feedback    2. Mark feedback reviewed    0. Back')
        else:
            print('  Feedback is unavailable for this account role. Contact an Owner.')
            return
        choice = prompt('Select feedback option (0 or Enter to go back)')
        if choice in ('0', ''):
            return
        try:
            if role == 'Customer' and choice == '1':
                text = prompt('Your feedback (required; maximum 2000 characters; /back to cancel)')
                if text.casefold() == '/back':
                    print('  Feedback submission cancelled; nothing was saved.')
                    continue
                raw_rating = prompt('Rating 1-5 (optional; Enter to skip)')
                if not raw_rating:
                    rating = None
                elif raw_rating in ('1', '2', '3', '4', '5'):
                    rating = int(raw_rating)
                else:
                    raise FeedbackError('Rating must be a whole number from 1 to 5, or blank to skip.')
                saved = svc.submitFeedback(user['userID'], text, rating)
                print(f'  Feedback #{saved.feedbackID} was successfully received and saved.')
            elif role == 'Customer' and choice == '2':
                submitted = svc.view_submitted_feedback(user['userID'])
                if not submitted:
                    print('  You have not submitted feedback yet. Choose option 1 to send a comment.')
                else:
                    _display_feedback(submitted)
            elif role in ('Employee', 'Owner') and choice == '1':
                records = svc.view_feedback(user['userID'])
                if not records:
                    print('  No customer feedback has been submitted yet. '
                          'A Customer can submit it from their own option 6 -> 1.')
                else:
                    _display_feedback(records)
            elif role in ('Employee', 'Owner') and choice == '2':
                pending = svc.view_feedback(user['userID'], status='Submitted')
                if not pending:
                    print('  There is no feedback waiting for review. '
                          'New customer submissions will appear here.')
                    input('\nPress Enter to continue...')
                    continue
                print('  Feedback awaiting review (choose an ID below):')
                _display_feedback(pending)
                target_id = _feedback_review_id()
                if target_id is None:
                    print('  Returned to the Feedback System menu.')
                    continue
                matching = next((item for item in pending if item.feedbackID == target_id), None)
                if matching is None:
                    # Distinguish an already-reviewed record from an unknown ID.
                    existing = svc.view_feedback(user['userID'], target_id)
                    if existing:
                        print(f'  Feedback #{target_id} has already been reviewed. '
                              'Select an ID marked Submitted.')
                    else:
                        print(f'  Feedback #{target_id} was not found. '
                              'Select an ID from the list or return with 0 / Enter.')
                    input('\nPress Enter to continue...')
                    continue
                if confirm('Mark this feedback as reviewed?'):
                    updated = svc.reviewFeedback(user['userID'], target_id)
                    print(f'  Feedback #{updated.feedbackID} is now {updated.status}.')
                else:
                    print('  Review cancelled; status was not changed.')
            else:
                print('  Invalid selection. Choose 1, 2, or 0 to go back.')
                input('\nPress Enter to continue...')
                continue
        except FeedbackStorageError as exc:
            print(f'  {exc}')
            print('  You may retry from this menu; no partial feedback was saved.')
        except FeedbackError as exc:
            print(f'  {exc}')
        except (sqlite3.Error, OSError) as exc:
            print('  Feedback is temporarily unavailable because the shop database '
                  'could not be accessed. Confirm the application folder is writable '
                  'and the database is available, then try again.')
        input('\nPress Enter to continue...')


def menu(svc: InventoryService, user: dict) -> None:
    while True:
        # Do not let an already-open session retain privileges after an Owner
        # disables the account or changes its role in another session.
        live = svc._read('''SELECT name,username,role FROM "User"
                            WHERE userID=? AND accountActive=1 AND passwordHash IS NOT NULL''',
                         (user['userID'],))
        if not live:
            print('  Your account is no longer active. Returning to login.')
            return
        user.update(live[0])
        if user['role'] == 'Customer':
            heading(f"ONIGIRI SHOP | Customer | {user['name']}")
            print('''
  CUSTOMER SERVICES
   5. My Loyalty                  6. Feedback System

  ACCOUNT
  22. My Profile                 23. Log out
   0. Exit
''')
            selection = prompt("Select an option")
            if selection == "0":
                raise SystemExit(0)
            if selection == "23":
                print("  Logged out.")
                return
            if selection not in ("5", "6", "22"):
                print("  Invalid selection. Customer inventory administration is not available.")
                continue
            try:
                if selection == "22":
                    profile_menu(ProfileService(svc.db_path), user)
                elif selection == "5":
                    loyalty_customer_menu(LoyaltyService(svc.db_path), user)
                else:
                    feedback_menu(FeedbackService(svc.db_path), user)
            except (ProfileError, LoyaltyError, FeedbackError, sqlite3.Error, OSError) as exc:
                print(f"  Request could not be completed: {exc}")
            input("\nPress Enter to return to the menu...")
            continue
        heading(f"ONIGIRI SHOP | Management System | {user['name']} ({user['role']})")
        print('''
  ORDERS & CUSTOMERS
   1. Create customer order             4. View recipes
   2. View/complete customer orders     5. Loyalty Program
   3. Create/edit recipe                6. Feedback System

  INVENTORY & PURCHASING
   7. View inventory                   12. Create inventory purchase order
   8. Add ingredient                   13. View inventory purchase orders
   9. Manually adjust inventory        14. Receive supplier delivery
  10. Set reorder level                15. Manage suppliers
  11. Review low-stock alerts          16. View transaction history

  MANAGEMENT & REPORTING
  17. Payroll (Owner)                  20. Manage users (Owner)
  18. Accounting Ledger (Owner)        21. Demo / backup / reset (Owner)
  19. Trend Predicting Dashboard

  ACCOUNT
  22. My Profile
  23. Log out
   0. Exit
''')
        selection = prompt("Select an option")
        if selection == "0":
            raise SystemExit(0)
        if selection == "23":
            print("  Logged out.")
            return
        actions = {
            "1": lambda: order_create(svc, user),
            "2": lambda: orders_menu(svc, user),
            "3": lambda: edit_recipe(svc),
            "4": lambda: recipes_menu(svc, user),
            "5": lambda: loyalty_staff_menu(LoyaltyService(svc.db_path), user),
            "6": lambda: feedback_menu(FeedbackService(svc.db_path), user),
            "7": lambda: inventory_view(svc),
            "8": lambda: create_ingredient(svc, user),
            "9": lambda: adjustment(svc, user),
            "10": lambda: set_reorder(svc),
            "11": lambda: alerts_menu(svc),
            "12": lambda: purchase_create(svc, user),
            "13": lambda: purchase_menu(svc, user),
            "14": lambda: delivery(svc, user),
            "15": lambda: suppliers_menu(svc),
            "16": lambda: transaction_history(svc),
            "17": lambda: payroll_menu(svc, user),
            "18": lambda: accounting_menu(user, svc.db_path),
            "19": lambda: TrendPredictingDashboard(svc.db_path).run(),
            "20": lambda: employees_menu(svc, user),
            "21": lambda: demo_menu(svc, user),
            "22": lambda: profile_menu(ProfileService(svc.db_path), user),
        }
        action = actions.get(selection)
        if not action:
            print("  Invalid selection. Choose one of the displayed numbers.")
            continue
        try:
            needs_login = action()
            if needs_login is True:
                return
        except (InventoryError, ProfileError, LoyaltyError, FeedbackError, PayrollError, AccountingError,
                sqlite3.Error, OSError) as exc:
            print(f"\n  Not saved: {exc}")
            if isinstance(exc, sqlite3.Error):
                print("  The database operation was rolled back. Please try again.")
        input("\nPress Enter to return to the menu...")


def main() -> None:
    heading("The Onigiri Shop | Management System")
    svc = InventoryService()
    from inventory_db import DEFAULT_DB
    if svc.created_database:
        print("  Created persistent database once:", DEFAULT_DB)
    else:
        print("  Using existing database (data preserved):", DEFAULT_DB)
    while True:
        if not svc.has_logins():
            print("\n  FIRST-TIME SETUP: No active logins exist.")
            print("  Create an owner account. Existing broad-system users are not deleted.")
            while True:
                try:
                    name = prompt("Owner's name")
                    username = prompt("Owner username")
                    pw = getpass("Owner password (8+ characters): ")
                    svc.create_user(name, username, pw, "Owner")
                    print("  Owner account created. You can now log in.")
                    break
                except InventoryError as exc:
                    print("  ", exc)
        heading("Login")
        username = prompt("Username (or 'exit' to quit)")
        if username.lower() == "exit":
            return
        password = getpass("Password: ")
        try:
            user = svc.login(username, password)
        except InventoryError as exc:
            print("  ", exc)
            continue
        print(f"  Welcome, {user['name']}.")
        menu(svc, user)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\n  Exiting. All committed data remains in the database.")
