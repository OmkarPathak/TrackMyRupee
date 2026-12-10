"""Shortcuts for the new-transfer form, worked out from the person's own earlier transfers: the pairs of accounts they move
money between most recently, the accounts they most often move money to, and the amounts they used for each pair."""
from collections import Counter

from .models import Transfer

LOOKBACK = 300          # transfers read; recent ones are what the shortcuts are for
PAIRS, OFTEN, AMOUNTS = 3, 3, 3


def _plain(amount) -> str:
    return format(amount.normalize(), 'f')


def transfer_shortcuts(user, form) -> dict:
    """{'pairs': [{'from', 'to', 'label'}], 'often': [{'id', 'name'}], 'amounts': {'from|to': ['5000', ...]}}, limited to the
    accounts the form offers (an account the plan has locked is not suggested)."""
    from_ids = {a.pk for a in form.fields['from_account'].queryset}
    to_ids = {a.pk for a in form.fields['to_account'].queryset}
    rows = (Transfer.objects.filter(user=user, from_account__is_active=True, to_account__is_active=True)
            .order_by('-date', '-id')
            .values_list('from_account_id', 'to_account_id', 'amount', 'from_account__name', 'to_account__name')[:LOOKBACK])
    pairs, amounts, names, destinations = [], {}, {}, Counter()
    for source, target, amount, source_name, target_name in rows:
        if source not in from_ids or target not in to_ids:
            continue
        names[target] = target_name
        destinations[target] += 1
        key = f'{source}|{target}'
        if key not in amounts:
            amounts[key] = []
            if len(pairs) < PAIRS:
                pairs.append({'from': source, 'to': target, 'label': f'{source_name} → {target_name}'})
        text = _plain(amount)
        if text not in amounts[key] and len(amounts[key]) < AMOUNTS:
            amounts[key].append(text)
    often = [{'id': pk, 'name': names[pk]} for pk, _count in destinations.most_common(OFTEN)]
    return {'pairs': pairs, 'often': often, 'amounts': amounts}
