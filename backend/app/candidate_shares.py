"""Canonical share suggestions without changing names preserved in originals."""
import re


def candidate_share_names(names, product_name):
    result = []
    product_name = (product_name or '').strip()
    for name in names:
        name = name.strip()
        suffix = name[len(product_name):].strip() if product_name and name.startswith(product_name) else name
        match = re.fullmatch(r'([A-Za-z])类(?:份额)?', suffix)
        if match:
            name = f'{match.group(1).upper()}类'
        if name not in result:
            result.append(name)
    return result


def normalize_candidate(candidate):
    names = re.split('[,，]', candidate.get('share_class') or '')
    return {**candidate, 'share_class': ','.join(candidate_share_names(names, candidate.get('product_name')))}
