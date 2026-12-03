from .cart_checkin import service as intake
from .battery_schemas import service as versions
from .trip_requirements import service as language
from .cart_neighbors import service as finder
from .charge_estimation import service as review
from .charge_estimation.assignment import assign_slots
from .battery_readings import service as signals
from .checkout_slip import service as results
from .domain import MARKET, FIELD_RULES
from .primitives import Principal, Problem, RequestFrame, integer, key, moment, record, vector
from .store import Store


class Desk:
    def __init__(self, db):
        self.store = Store(db)

    def _write(self,fn,*args):
        with self.store.transaction(write=True) as conn:
            return fn(conn,*args)

    def stage(self, request):
        return self._write(intake.register,request,FIELD_RULES,MARKET)

    def release(self, request):
        def publish(conn):
            upload_id = request.get('batch')
            if upload_id is not None:
                source = key(upload_id,'batch')
                inserts = intake.get(conn,source)['rows']
            elif 'aliases' in request:
                source = 'dictionary'
                inserts = ()
            else:
                raise Problem('RELEASE_HAS_NO_SOURCE')
            return versions.release(conn,request.get('expected'),inserts,request.get('aliases'),source,moment(request.get('at')))
        return self._write(publish)

    def restore(self, request):
        return self._write(versions.restore,request.get('expected'),request.get('target'),moment(request.get('at')))

    def update(self, request):
        def apply(conn):
            deployed = versions.head(conn)
            return signals.write(conn,request,deployed)
        return self._write(apply)

    def lookup(self, request, actor):
        return self.lookup_many({'queries':[request]},actor)['decisions'][0]

    def lookup_many(self, request, actor):
        def responding(conn):
            catalog = versions.head(conn)
            messages = vector(request.get('queries'),'queries',24)
            prepared, order, queries, seen = [], [], [], {}
            for message in messages:
                work = prepare_query(conn,catalog,record(message,'query'),actor)
                event, signature = work[4], work[3]
                if event.request in seen:
                    if seen[event.request] != signature:
                        raise Problem('REQUEST_ID_CONFLICT','request',409)
                else:
                    seen[event.request] = signature
                    order.append(event.request)
                    prepared.append(work)
                queries.append(event.request)
            slots = dict(zip(order, dispatch(prepared)))
            issued = {name: deliver(*work, slots[name]) for name, work in zip(order, prepared)}
            return {'edition':catalog.number,'decisions':[issued[name] for name in queries]}
        return self._write(responding)

    def bootstrap(self, plan):
        with self.store.transaction(write=True) as con:
            latest = versions.head(con)
            if latest.number:
                raise Problem('BOOTSTRAP_REQUIRES_EMPTY_DESK',status=409)
            accepted = intake.register(con,plan['feed'],FIELD_RULES,MARKET)
            edition = versions.release(con,0,intake.get(con,accepted['batch'])['rows'],plan['aliases'],accepted['batch'],plan['at'])
            current = versions.head(con)
            applied = [signals.write(con,event,current) for event in plan['before']]
            return {'import':accepted,'release':edition,'signals':applied}

    def inspect(self):
        with self.store.transaction() as conn:
            live = versions.head(conn)
            return {'edition':live.number,'stamp':live.stamp,'current_records':len(live.rows),
                    'remembered_withdrawals':len(live.tombstones),'dictionary_entries':len(live.aliases),
                    'history':versions.history(conn,40),'traffic':results.reconcile(conn)}

    def health(self):
        return self.store.healthy()


def prepare_query(conn, catalog, request, actor):
    event = RequestFrame.read(request,actor)
    if event.follows is not None and actor.name=='anonymous':
        raise Problem('CONVERSATION_REQUIRES_IDENTITY',status=401)
    identity = f'{actor.market}:{actor.role}:{actor.name}'
    prior, signature = results.guard(conn,identity,event.request,request)
    back_reference = results.previous(conn,identity,event.follows)
    interpreted = language.prepare(event,catalog,back_reference)
    now = signals.snapshot(conn,catalog,event.at)
    found = finder.retrieve(interpreted,catalog,event,now)
    decision = review.decide(found,now,event,interpreted)
    return conn,prior,identity,signature,event,interpreted,found,decision


def deliver(conn, prior, identity, signature, event, interpreted, found, decision, slot=None):
    return results.issue(conn,prior,identity,signature,event,interpreted,found,decision,slot)


def dispatch(prepared):
    """Give each class one cart, matching its alternatives against the batch.

    Candidates arrive already vetted by the policy layer, so a withdrawn cart
    or one whose charged range cannot cover the trip never enters a preference
    list and cannot be handed out regardless of its retrieval rank.
    """
    preferences = []
    for work in prepared:
        event, decision = work[4], work[-1]
        keys = tuple(entry.hit.row['key'] for entry in decision.allowed)
        preferences.append((event.request, keys))
    return assign_slots(preferences)


def principal(role, identity=None):
    return Principal(identity or 'local-console',role,MARKET)
