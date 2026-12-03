from collections import Counter
from dataclasses import asdict

from .contracts import Receipt
from ..primitives import Problem


def project_rows(source, cap):
    for place, decision in enumerate(source, 1):
        if place > cap:
            break
        material = decision.hit.row
        yield dict(group=material['group'],key=material['key'],revision=material['revision'],label=material['label'],
                   rank=place,score=round(decision.value,6),reason=decision.reason,details={**decision.details},
                   until=material['closes'],sources=list(decision.hit.routes),matched=list(decision.hit.overlap))


def resolve_slot(slot, decided):
    """The one cart this class actually drives away with, if any."""
    candidates = [decision.hit.row['key'] for decision in decided.allowed]
    if slot is None:
        granted = candidates[0] if candidates else None
    else:
        granted = slot.cart
    if granted is not None and granted not in candidates:
        raise RuntimeError('dispatched cart is not eligible for this request')
    if granted is None:
        return {'outcome':'NO_CART','cart':None,'preference_rank':None,
                'reason':'NO_ELIGIBLE_CART' if not candidates else 'ALLOCATED_ELSEWHERE',
                'alternatives':candidates}
    return {'outcome':'ASSIGNED','cart':granted,'preference_rank':candidates.index(granted)+1,
            'alternatives':[name for name in candidates if name != granted]}


def compile_result(frame, query, retrieved, decided):
    count = Counter(entry.eligible for entry in (*decided.allowed,*decided.withheld))
    if sum(count.values()) != len(retrieved.hits):
        raise RuntimeError('unaccounted result in ranking projection')
    rendered = list(project_rows(decided.allowed, frame.size))
    contribution = Counter(term for record in rendered for term in record['matched'])
    attribution = Counter(discard.reason for discard in decided.withheld)
    rates = {term: int(contribution[term]>0) for term in query.positive}
    output = dict(rendered=len(rendered),indexed=retrieved.pool_size,considered=len(retrieved.hits),
                  eligible=count[True],withheld=count[False],query_coverage=sum(rates.values())/max(1,len(rates)))
    return rendered,attribution,output


def render(frame, terms, retrieval, policy, slot=None):
    if terms.edition != policy.edition or retrieval.edition != terms.edition:
        raise Problem('RECEIPT_VERSION_MISMATCH', status=409)
    dispatch = resolve_slot(slot, policy)
    entries, reasons, metrics = compile_result(frame, terms, retrieval, policy)
    receipt = {'status':'matched' if entries else 'insufficient_evidence', 'operation':'borrow-cart',
               'rows':entries, 'metrics':metrics, 'filters':dict(sorted(reasons.items())),
               'dispatch':dispatch,
               'query':{'effective':terms.changed,'follows_context':terms.carried,
                        'changes':[asdict(span) for span in terms.rewrites]},
               'business_checks':policy.review,'retrieval_paths':retrieval.route_counts, 'versions':{'terms':terms.edition,'index':retrieval.edition,
                   'policy':policy.edition,'receipt':policy.edition},
               'business_result':operational_view(entries,reasons,dispatch),
               'cart_dispatch': cart_dispatch(entries,metrics,dispatch)}
    return Receipt(policy.edition, terms.stamp, policy.signal_head, frame.request, receipt)


def operational_view(rows, suppressed, dispatch):
    sources = {}
    fallback_keys = []
    for row in rows:
        box = row['details']
        source = box.get('rate_source',box.get('source','published'))
        sources[source] = sources.get(source,0)+1
        if source in ('floor','conservative','inspection_boundary'):
            fallback_keys.append(row['key'])
    return {'observed_sources':sources,'fallback_results':fallback_keys,
            'supply_unavailable':sum(suppressed.values()),'parking_slot':dispatch['cart'],
            'no_cart':dispatch['outcome']=='NO_CART'}


def cart_dispatch(rows, stat, dispatch):
    issued = tuple(row for row in rows if row['revision'] > 0)
    shortest_certified_range_km = min((line['details']['range_km'] for line in issued if line['details'].get('range_km') is not None),default=None)
    scoped = {}
    for delivered in issued:
        bucket = delivered['group']
        row = {'record':delivered['key'], 'revision':delivered['revision'], 'reason':delivered['reason']}
        scoped.setdefault(bucket,[]).append(row)
    return {'shortest_certified_range_km':shortest_certified_range_km,'issued_by_group':scoped,
            'omitted_candidates':stat['eligible']-stat['rendered'],
            'outcome':dispatch['outcome'],'slot':dispatch['cart'],'alternatives':dispatch['alternatives']}
