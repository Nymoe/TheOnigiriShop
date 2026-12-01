"""Complete optional sample scenario built and checked before publishing it."""
from contextlib import closing
from datetime import date, timedelta
import hashlib
import math
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from inventory_db import connect, transaction
from inventory_service import InventoryService, InventoryError, NO_PAYMENT_DUE
from sample_users import load_sample_users
from loyalty_service import LoyaltyService
from feedback_service import FeedbackService
from payroll_service import PayrollService
from accounting_service import AccountingLedger
from demo_timestamps import snapshot_demo_events, randomize_new_demo_events
from demo_tools import (populate_demo_data, populate_trend_history, populate_accounting_activity,
                        populate_payroll_activity, backup_database, _safe_swap, _require_demo_owner,
                        INGREDIENTS, RECIPES, SUPPLIERS)


def load_complete_demo(svc, actor):
    live=Path(svc.db_path).resolve()
    with closing(connect(live)) as db:
        _require_demo_owner(db,actor)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='DemoDataSet'").fetchone() and db.execute(
            "SELECT 1 FROM DemoDataSet WHERE dataset='complete_desktop_v1'").fetchone():
            return {'already_loaded':True}
    original=hashlib.sha256(live.read_bytes()).digest()
    with TemporaryDirectory(prefix='.onigiri_demo_',dir=live.parent) as folder:
        stage=Path(folder)/'shop.db'
        with closing(sqlite3.connect(live.as_uri()+'?mode=ro',uri=True)) as source, closing(sqlite3.connect(stage)) as target:
            source.backup(target)
        sample=InventoryService(stage)
        with closing(connect(stage)) as db:
            event_boundary=snapshot_demo_events(db)
        starting_inventory=sample.inventory()
        existing_ingredients={row['ingredientName'].casefold() for row in starting_inventory}
        if not starting_inventory:populate_demo_data(sample,actor)
        else:
            # Add missing sample setup without replacing existing menu or stock.
            ingredients={r['ingredientName'].casefold():r['ingredientID'] for r in starting_inventory}
            for name,unit,quantity,reorder in INGREDIENTS:
                if name.casefold() not in ingredients:
                    ingredients[name.casefold()]=sample.add_ingredient(name,unit,quantity,reorder,actor)
            recipes={r['name'].casefold() for r in sample.recipes()}
            for name,price,components in RECIPES:
                if name.casefold() not in recipes:
                    rid=sample.add_recipe(name,price)
                    for ingredient,quantity in components.items():sample.set_recipe_ingredient(rid,ingredients[ingredient.casefold()],quantity)
            suppliers={r['name'].casefold() for r in sample.suppliers()}
            for name,contact in SUPPLIERS:
                if name.casefold() not in suppliers:sample.add_supplier(name,contact)
        load_sample_users(sample,actor)
        def loaded(key):
            with closing(connect(stage)) as db:
                return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='DemoDataSet'").fetchone() and
                    db.execute('SELECT 1 FROM DemoDataSet WHERE dataset=?',(key,)).fetchone())
        # Existing individually imported packages are retained.
        if not loaded('trend_12day_v1'):populate_trend_history(sample,actor,extended=True)
        if not loaded('accounting_examples_v1'):populate_accounting_activity(sample,actor)
        sample_names={r[0].casefold() for r in INGREDIENTS}
        sample_items=[r for r in sample.inventory() if r['ingredientName'].casefold() in sample_names]
        supplier_names={row[0].casefold() for row in SUPPLIERS}
        sample_suppliers=[r for r in sample.suppliers() if r['name'].casefold() in supplier_names]
        with closing(connect(stage)) as db:
            employee = db.execute("""SELECT u.userID FROM DemoUserImport d JOIN "User" u ON u.userID=d.userID
                                     WHERE u.accountActive=1 AND u.role='Employee' ORDER BY u.userID LIMIT 1""").fetchone()
        purchaser = employee['userID'] if employee else actor
        for index,supplier in enumerate(sample_suppliers[:3]):
            item=sample_items[index % len(sample_items)]
            po=sample.create_purchase_order({item['ingredientID']:20},'Complete fictional sample PO',
                user_id=purchaser,supplier_id=supplier['supplierID'],unit_costs={item['ingredientID']:.1})
            if index<2:
                if employee:sample.approveInventoryOrder(po,actor)
                qty=20 if index==0 else 5
                sample.receive_delivery({item['ingredientID']:qty},actor,purchase_order_id=po,
                    purchase_amount=qty*.1,invoice_reference=f'DEMO-COMPLETE-PO-{index}')
        item=sample_items[0]
        sample.updateQuantity(item['ingredientID'],'remove',1,actor,'Complete sample spoilage',accounting_amount=2)
        with closing(connect(stage)) as db:
            employees=[dict(r) for r in db.execute('''SELECT e.employeeID FROM Employee e
                JOIN DemoUserImport d ON d.userID=e.userID JOIN "User" u ON u.userID=e.userID
                WHERE u.accountActive=1 AND e.isActive=1 ORDER BY u.userID''')]
            customers=[dict(r) for r in db.execute('''SELECT c.customerID,c.userID FROM Customer c
                JOIN DemoUserImport d ON d.userID=c.userID JOIN "User" u ON u.userID=c.userID
                WHERE u.accountActive=1 ORDER BY u.userID''')]
        pay=PayrollService(stage)
        rates={e.employeeID:e.hourlyRate for e in pay.employees(actor)}
        for employee in employees:
            if rates.get(employee['employeeID'],0)<=0:pay.set_hourly_rate(actor,employee['employeeID'],18)
        if not loaded('payroll_examples_v1'):populate_payroll_activity(sample,actor)
        for offset in (1,2):
            day=date.today()-timedelta(days=offset)
            existing={p['payDate'] for p in pay.payrolls(actor)}
            while day.isoformat() in existing:day-=timedelta(days=1)
            pid=pay.open_payroll(actor,day.isoformat())
            for employee in employees:pay.enter_hours(actor,pid,employee['employeeID'],8)
            if offset==2:
                pay.calculate(actor,pid)
                pay.approvePayroll(actor,pid)
                pay.pay_stubs(actor,pid)
        loyalty=LoyaltyService(stage);loyalty.ensure_sample_rewards()
        feedback=FeedbackService(stage)
        recipe=next((r for r in sample.recipes(available_only=True) if r['name'] in {v[0] for v in RECIPES}
            and r['price']>0 and sample.recipe_ingredients(r['recipeID'])),None)
        if not recipe:
            name, price, components = RECIPES[0]
            names = {r['name'].casefold() for r in sample.recipes()}
            name = f'{name} (Demo checkout)'
            while name.casefold() in names:
                name += ' Demo'
            rid = sample.add_recipe(name, price)
            ingredient_ids = {r['ingredientName'].casefold(): r['ingredientID'] for r in sample.inventory()}
            for ingredient, quantity in components.items():
                sample.set_recipe_ingredient(rid, ingredient_ids[ingredient.casefold()], quantity)
            recipe = {'recipeID': rid, 'price': price}
        if not customers:raise InventoryError('Complete demo needs active sample customers. No changes were applied.')
        def order_for(customer, servings):
            needs={r['ingredientID']:r['quantityRequired']*servings for r in sample.recipe_ingredients(recipe['recipeID'])}
            stock={r['ingredientID']:r['quantityOnHand'] for r in sample.inventory()}
            shortages={iid:qty-stock[iid]+1 for iid,qty in needs.items() if qty>stock[iid]}
            if shortages:sample.receive_delivery(shortages,actor,purchase_amount=100,invoice_reference='')
            return sample.create_customer_order({recipe['recipeID']:servings},actor,customer['customerID'])
        reward=loyalty.rewards()[0]
        for index,customer in enumerate(customers):
            loyalty.enroll_existing_customer(customer['userID'],actor)
            # Leave enough points for each demo customer to redeem the least
            # expensive active reward, including the customer who redeems below.
            target=reward['pointsCost']*(2 if index==0 else 1)
            balance=loyalty.retrieve_customer_account(customer['customerID'])['pointsBalance']
            needed=max(0,target-balance)
            servings=max(2,math.ceil(needed/(loyalty.points_per_dollar*recipe['price'])))
            if index==0:
                ledger_balance=AccountingLedger(stage).calculateSummary().balance
                servings=max(servings,math.ceil((max(0,-ledger_balance)+2000)/recipe['price']))
            oid=order_for(customer,servings)
            loyalty.complete_order_with_loyalty(actor,customer['customerID'],oid,payment_method='Cash')
            entry=feedback.submitFeedback(customer['userID'],'Sample feedback: delicious onigiri and friendly service.',5)
            if index%2:feedback.reviewFeedback(actor,entry.feedbackID)
        first=customers[0]
        oid=order_for(first,max(2,math.ceil(reward['discountAmount']/recipe['price'])))
        quote=loyalty.preview_purchase(first['customerID'],oid,reward_id=reward['rewardID'])
        loyalty.complete_order_with_loyalty(actor,first['customerID'],oid,reward_id=reward['rewardID'],
            payment_method='External card' if quote.final_amount else NO_PAYMENT_DUE)
        pending=sample.create_customer_order({recipe['recipeID']:1},actor,first['customerID'])
        sample.cancel_customer_order(pending)
        # Leave stock for the pending orders and twelve additional servings
        # of each available demo recipe. Only demo ingredient stock is topped up.
        reserve={}
        demo_recipes={row[0].casefold() for row in RECIPES}
        for row in sample.recipes(available_only=True):
            if row['name'].casefold() in demo_recipes:
                for component in sample.recipe_ingredients(row['recipeID']):
                    iid=component['ingredientID']
                    reserve[iid]=reserve.get(iid,0)+12*component['quantityRequired']
        with closing(connect(stage)) as db:
            for iid,qty in db.execute('''SELECT ri.ingredientID,SUM(ri.quantityRequired*line.quantity)
                FROM "Order" o JOIN OrderRecipe line ON line.orderID=o.orderID
                JOIN RecipeIngredient ri ON ri.recipeID=line.recipeID
                WHERE o.status='Pending' AND o.deletedAt IS NULL GROUP BY ri.ingredientID'''):
                reserve[iid]=reserve.get(iid,0)+qty
        restock={r['ingredientID']:round(reserve.get(r['ingredientID'],0)-r['quantityOnHand'],8)
                 for r in sample.inventory()
                 if r['ingredientName'].casefold() in sample_names
                 and reserve.get(r['ingredientID'],0)>r['quantityOnHand']+0.000001}
        if restock:sample.receive_delivery(restock,actor)
        rice=next(row for row in sample.inventory() if row['ingredientName'].casefold()=='sushi rice')
        # A two-item demo checkout crosses the rice threshold. Receiving the
        # confirmed shipment lets staff clear the same alert in the demo.
        plain=next((r for r in sample.recipes(available_only=True) if r['name']=='Plain Onigiri'),None)
        if rice['ingredientName'].casefold() not in existing_ingredients and plain:
            per_serving=next((r['quantityRequired'] for r in sample.recipe_ingredients(plain['recipeID'])
                              if r['ingredientID']==rice['ingredientID']),0)
            if per_serving and rice['quantityOnHand']>per_serving:
                sample.set_reorder_level(rice['ingredientID'],rice['quantityOnHand']-per_serving)
        rice_supplier=next(r for r in sample_suppliers if r['name'].casefold()==SUPPLIERS[0][0].casefold())
        sample.create_purchase_order({rice['ingredientID']:2000},'Demo rice delivery',
            user_id=actor,supplier_id=rice_supplier['supplierID'],
            unit_costs={rice['ingredientID']:.025})
        for index,item in enumerate([r for r in sample.inventory() if r['ingredientName'].casefold() in sample_names][:3]):
            sample.set_reorder_level(item['ingredientID'],item['quantityOnHand']+1)
            alert=next(a for a in sample.alerts() if a['ingredientID']==item['ingredientID'])
            if index:sample.update_alert(alert['alertID'],'Reviewed' if index==1 else 'Closed')
        AccountingLedger(stage).reconcile_with_report()
        with transaction(stage) as db:
            randomize_new_demo_events(db,event_boundary)
            db.execute("INSERT INTO DemoDataSet(dataset) VALUES('complete_desktop_v1')")
            if db.execute('PRAGMA foreign_key_check').fetchall():raise InventoryError('Sample data failed relationship checks.')
        if hashlib.sha256(live.read_bytes()).digest()!=original:
            raise InventoryError('The database changed during sample preparation. Close other sessions and retry; nothing was replaced.')
        safety=backup_database(svc,'before_complete_demo')
        _safe_swap(stage,live)
    return {'already_loaded':False,'backup':str(safety)}
