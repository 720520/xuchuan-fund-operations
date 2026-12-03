from copy import deepcopy

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.candidate_shares import candidate_share_names
from app.models import ParseJob, ShareClass
from app.product_candidates import parsed_candidates
from app.schemas import ProductCandidateCreate
from conftest import login
from test_product_candidates import incoming, incoming_class_nav, run


def test_only_exact_product_prefix_and_explicit_class_are_collapsed():
    assert candidate_share_names([
        'A类', 'B类', '测试基金A类', '测试基金B类', '总',
        '另一基金B类', '优先份额', '测试基金特别B类',
    ], '测试基金') == ['A类', 'B类', '总', '另一基金B类', '优先份额', '测试基金特别B类']


def test_cached_candidates_are_normalized_without_rewriting_source():
    result = {'errors': [{'candidate': {'product_name': '测试基金',
        'share_class': '总，测试基金A类,A类,测试基金B类,B类'}}]}
    original = deepcopy(result)
    job = ParseJob(result=result)
    assert parsed_candidates(job)[0]['share_class'] == '总,A类,B类'
    assert job.result == original


def test_stale_confirmation_form_cannot_create_duplicate_aliases():
    data = ProductCandidateCreate(code='TEST', name='测试基金',
        shares=['A类', 'B类', '测试基金A类', '测试基金B类', '总'])
    assert data.shares == ['A类', 'B类', '总']
    with pytest.raises(ValidationError):
        ProductCandidateCreate(code='TEST', name='测试基金', shares=[''])


def test_legacy_valuation_names_merge_with_nav_classes_and_confirm(env):
    app, client, ids = env
    login(client)
    name = '吉余天乙1号私募证券投资基金'
    _, doc = incoming(env, code='SVH342', name=name)
    run(env)
    with app.state.factory.begin() as db:
        job = db.scalar(select(ParseJob).where(ParseJob.document_id == doc))
        result = deepcopy(job.result)
        result['errors'][0]['candidate']['share_class'] = f'总,{name}A类,{name}B类'
        job.result = result
    incoming_class_nav(env, 'SVH342', 'A级', name=name, suffix='a')
    mail, _ = incoming_class_nav(env, 'T06761', 'B级', name=name, suffix='b')
    group = client.get(f'/api/mail-items/{mail}/product-candidates').json()['items'][0]
    assert group['candidate']['share_class'] == 'A类,B类,总'
    assert group['code_variants'] == [
        {'code': 'SVH342', 'shares': ['A类', 'B类', '总']},
        {'code': 'T06761', 'shares': ['B类']},
    ]
    response = client.post(f'/api/documents/{doc}/confirm-product', json={
        'code': 'SVH342', 'name': name,
        'shares': ['A类', 'B类', f'{name}A类', f'{name}B类', '总'],
    })
    assert response.status_code == 201, response.text
    assert response.json()['requeued_documents'] == 3
    with app.state.factory() as db:
        assert set(db.scalars(select(ShareClass.name).where(
            ShareClass.product_id == response.json()['id']))) == {'总', 'A类', 'B类'}
