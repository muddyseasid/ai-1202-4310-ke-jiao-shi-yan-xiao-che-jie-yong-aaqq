from cartcharge.charge_estimation.assignment import assign_slots
from cartcharge.desk import Desk
from cartcharge.domain import ROUTE
from cartcharge.http_api import dispatch as dispatch_http
from tests import Workspace


class TestAssignment(Workspace):
    def test_one_cart_is_never_given_to_two_classes(self):
        slots = assign_slots([('class-a', ('desk-a', 'desk-b')), ('class-b', ('desk-a', 'desk-b'))])
        granted = [slot.cart for slot in slots]
        self.assertCountEqual(granted, ['desk-a', 'desk-b'])
        self.assertTrue(all(slot.outcome == 'ASSIGNED' for slot in slots))

    def test_early_class_moves_to_alternative_for_member_with_no_other_option(self):
        # The short trip likes the long-range cart first, but only the later
        # long trip can use it, so the earlier class gives it up.
        short = ('class-short', ('long-range', 'short-range'))
        long = ('class-long', ('long-range',))
        slots = assign_slots([short, long])
        self.assertEqual([slot.cart for slot in slots], ['short-range', 'long-range'])
        self.assertEqual(slots[1].rank, 1)

    def test_class_without_reachable_alternative_gets_no_cart(self):
        slots = assign_slots([('class-a', ('shared',)), ('class-b', ('shared',)), ('class-c', ('shared', 'own'))])
        self.assertEqual([slot.outcome for slot in slots], ['ASSIGNED', 'NO_CART', 'ASSIGNED'])
        self.assertEqual([slot.cart for slot in slots], ['shared', None, 'own'])

    def test_no_candidates_is_a_clean_no_cart(self):
        slots = assign_slots([('class-a', ())])
        self.assertEqual(slots[0].outcome, 'NO_CART')
        self.assertIsNone(slots[0].cart)


class TestBatchDispatch(Workspace):
    def ask(self, distance, request):
        return {**self.case['normal'], 'request': request,
                'facts': {**self.case['normal']['facts'], 'distance_km': distance}}

    def test_shared_carts_are_split_across_the_batch(self):
        self.install_catalog()
        self.install_observations()
        batch = self.desk.lookup_many({'queries':[self.ask(1.2,'class-a'), self.ask(1.2,'class-b')]},self.reader)
        granted = [entry['dispatch']['cart'] for entry in batch['decisions']]
        self.assertCountEqual(granted, ['desk-a', 'desk-b'])
        self.assertEqual(len(set(granted)), len(granted))
        for entry in batch['decisions']:
            slot = entry['dispatch']
            self.assertEqual(slot['outcome'], 'ASSIGNED')
            self.assertNotIn(slot['cart'], slot['alternatives'])
        self.assertEqual(batch['decisions'][0]['dispatch']['preference_rank'], 1)
        self.assertEqual(batch['decisions'][1]['dispatch']['preference_rank'], 2)

    def test_single_query_still_gets_a_cart(self):
        self.install_catalog()
        self.install_observations()
        alone = self.desk.lookup(self.ask(1.2,'alone'),self.reader)
        self.assertEqual(alone['dispatch']['cart'], 'desk-a')
        self.assertEqual(alone['dispatch']['outcome'], 'ASSIGNED')
        self.assertEqual(alone['cart_dispatch']['slot'], 'desk-a')

    def test_short_trip_gives_up_the_cart_the_long_trip_needs(self):
        self.install_catalog()
        self.install_observations()
        batch = self.desk.lookup_many({'queries':[self.ask(1.2,'early-short'), self.ask(2.0,'later-long')]},self.reader)
        early, later = batch['decisions']
        self.assertEqual(later['dispatch']['cart'], 'desk-a')
        self.assertEqual(later['dispatch']['preference_rank'], 1)
        self.assertEqual(early['dispatch']['cart'], 'desk-b')
        self.assertEqual(early['dispatch']['preference_rank'], 2)
        self.assertEqual(early['dispatch']['alternatives'], ['desk-a'])

    def test_blocked_or_short_range_cart_is_never_dispatched_however_it_ranks(self):
        self.install_catalog()
        self.install_observations()
        self.desk.update({'event':'block-desk-a','kind':'block','target':'desk-a','revision':1,'at':self.at,'data':{}})
        batch = self.desk.lookup_many({'queries':[self.ask(1.2,'only-class'), self.ask(2.0,'long-class')]},self.reader)
        self.assertEqual(batch['decisions'][0]['dispatch']['cart'],'desk-b')
        self.assertEqual(batch['decisions'][1]['dispatch']['outcome'],'NO_CART')
        self.assertEqual(batch['decisions'][1]['dispatch']['reason'],'NO_ELIGIBLE_CART')
        self.assertNotIn('desk-b',{row['key'] for row in batch['decisions'][1]['rows']})

    def test_withdrawn_cart_leaves_no_dispatch_candidate(self):
        self.install_catalog()
        self.install_observations()
        self.desk.stage({'batch':'retire','rows':[{'key':'desk-b','revision':2,'withdraw':True}]})
        self.desk.release({'expected':1,'batch':'retire'})
        batch = self.desk.lookup_many({'queries':[self.ask(1.2,'one'), self.ask(1.2,'two')]},self.reader)
        self.assertEqual(batch['decisions'][0]['dispatch']['cart'],'desk-a')
        self.assertEqual(batch['decisions'][1]['dispatch']['outcome'],'NO_CART')

    def test_whole_batch_reads_one_edition_and_survives_rollback(self):
        self.install_catalog()
        self.install_observations()
        self.desk.stage(self.case['delta'])
        self.desk.release({'expected':1,'batch':self.case['delta']['batch'],'aliases':self.case['aliases_next']})
        self.desk.restore({'expected':2,'target':1})
        batch = self.desk.lookup_many({'queries':[self.ask(1.2,'roll-a'), self.ask(1.2,'roll-b')]},self.reader)
        self.assertEqual(batch['edition'],3)
        self.assertEqual({entry['edition'] for entry in batch['decisions']},{3})
        for entry in batch['decisions']:
            self.assertEqual(set(entry['versions'].values()),{3})
            self.assertEqual({row['revision'] for row in entry['rows'] if row['key']=='desk-a'},{1})

    def test_repeated_request_key_is_one_class_and_returns_the_same_slot(self):
        self.install_catalog()
        self.install_observations()
        batch = self.desk.lookup_many({'queries':[self.ask(1.2,'class-a'), self.ask(1.2,'class-b'), self.ask(1.2,'class-a')]},self.reader)
        self.assertEqual(len(batch['decisions']), 3)
        self.assertEqual(batch['decisions'][0], batch['decisions'][2])
        self.assertEqual(batch['decisions'][1]['dispatch']['cart'], 'desk-b')

    def test_dispatch_summary_counts_class_outcomes_across_restart(self):
        self.install_catalog()
        self.install_observations()
        self.desk.update({'event':'block-desk-b','kind':'block','target':'desk-b','revision':1,'at':self.at,'data':{}})
        self.desk.lookup_many({'queries':[self.ask(1.2,'stat-a'), self.ask(1.2,'stat-b')]},self.reader)
        summary = Desk(self.path).inspect()['traffic']
        self.assertEqual(summary['allocations'],{'ASSIGNED':1,'NO_CART':1})

    def test_http_batch_route_dispatches_the_whole_batch(self):
        self.install_catalog()
        self.install_observations()
        status, answer = dispatch_http(self.desk,'POST',ROUTE+'/batch',
                                       {'queries':[self.ask(1.2,'http-a'), self.ask(1.2,'http-b')]})
        self.assertEqual(status, 200)
        self.assertCountEqual([entry['dispatch']['cart'] for entry in answer['decisions']],
                              ['desk-a', 'desk-b'])
