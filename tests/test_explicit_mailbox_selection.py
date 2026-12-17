import pytest
from sqlmodel import SQLModel,Session,create_engine
from core.db import OutlookAccountModel,AccountModel
from core.base_mailbox import OutlookMailbox,create_mailbox
from services.mail_pool_selection import validate_pool_selection


@pytest.fixture
def pool(tmp_path,monkeypatch):
    import core.db as db
    engine=create_engine('sqlite:///'+str(tmp_path/'selection.db'),connect_args={'check_same_thread':False})
    SQLModel.metadata.create_all(engine);monkeypatch.setattr(db,'engine',engine)
    ids=[]
    with Session(engine) as s:
        for i in range(3):
            row=OutlookAccountModel(email=f'select-{i}@example.invalid',password='',account_type='mailapi_url',mailapi_url='https://inbox.example.invalid/key')
            s.add(row);s.commit();s.refresh(row);ids.append(row.id)
    yield engine,ids
    engine.dispose()


def test_selected_mailbox_wins_over_first_pool_entry(pool):
    _,ids=pool
    box=create_mailbox('microsoft',extra={'mail_import_source':'mailapi','mailbox_pool_ids':[ids[2]]})
    assert box.get_email().email=='select-2@example.invalid'
    with pytest.raises(RuntimeError,match='不会改用其他邮箱'):box.get_email()


def test_selected_mailboxes_are_not_leased_twice(pool):
    _,ids=pool
    a=OutlookMailbox(mail_import_source='mailapi',pool_account_ids=[ids[1]])
    b=OutlookMailbox(mail_import_source='mailapi',pool_account_ids=[ids[1]])
    assert a.get_email().email=='select-1@example.invalid'
    with pytest.raises(RuntimeError):b.get_email()


def test_preflight_checks_count_status_and_type_without_leasing(pool):
    engine,ids=pool
    extra={'mail_provider':'microsoft','mail_import_source':'mailapi','mailbox_pool_ids':[ids[1]]}
    validate_pool_selection(extra,1)
    with Session(engine) as s:assert s.get(OutlookAccountModel,ids[1]).status=='available'
    with pytest.raises(ValueError,match='数量'):validate_pool_selection(extra,2)
    with pytest.raises(ValueError,match='收码方式'):validate_pool_selection({**extra,'mail_import_source':'outlook'},1)
    with Session(engine) as s:
        row=s.get(OutlookAccountModel,ids[1]);row.enabled=False;s.add(row);s.commit()
    with pytest.raises(ValueError,match='停用'):validate_pool_selection(extra,1)


def test_preflight_rejects_registered_email(pool):
    engine,ids=pool
    with Session(engine) as s:s.add(AccountModel(platform='chatgpt',email='select-0@example.invalid',password='pw'));s.commit()
    with pytest.raises(ValueError,match='使用'):validate_pool_selection({'mail_provider':'microsoft','mail_import_source':'mailapi','mailbox_pool_ids':[ids[0]]},1)


@pytest.mark.parametrize('ids',[[True],['1'],[-1],{'id':1}])
def test_invalid_selection_cannot_become_an_unrestricted_pool(ids):
    with pytest.raises(ValueError):OutlookMailbox(pool_account_ids=ids)
