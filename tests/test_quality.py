"""Offline regression and scale tests, using the Actor entry point and official API fixtures."""
import asyncio
from types import SimpleNamespace
import httpx
import pytest
from src import main as app
from src.ats import AtsClient
from src.country import infer_country

@pytest.mark.parametrize('location,code', [
    ('Paris, Texas','US'),('London, Ontario','CA'),('Berlin, NH','US'),
    ('Dublin, Ohio','US'),('San Jose, Costa Rica','CR'),
    ('San Francisco, CA','US'),('Berlin, DE','DE'),('Hybrid','None'),
    ('Remote, Canada; Remote, United States','CA; US'),
])
def test_location(location,code):
    assert infer_country(location) == (None if code == 'None' else code)

def test_filter_exact_iso():
    assert not app.matches({'location':'Denver', 'country':'US'}, {'locations':['DE']}, None)
    assert app.matches({'location':'Hybrid','country':'DE'}, {'locations':['DE']}, None)
    assert app.matches({'location':'Hybrid','country':'CA; DE'}, {'locations':['DE']}, None)

def test_official_greenhouse_offices_without_description():
    async def run():
        def reply(request):
            if request.url.path.endswith('/jobs'):
                assert request.url.params.get('content') == 'true'
                return httpx.Response(200,json={'jobs':[{'id':1,'title':'Engineer','location':{'name':'In-Office'},'offices':[{'name':'Berlin, Germany'},{'name':'Paris, France'}],'content':'private fixture content'}]})
            return httpx.Response(200,json={'name':'Fixture'})
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            ats=AtsClient(client,False,'text',None,0)
            rows=[row async for row in ats.fetch('greenhouse','fixture')]
            assert rows[0]['location']=='In-Office'
            assert rows[0]['locations']==['In-Office','Berlin, Germany','Paris, France']
            assert rows[0]['description'] is None
            assert rows[0]['workplaceType']=='onsite'
            assert app.fill_country(rows[0])['country']=='DE; FR'
    asyncio.run(run())

class FakeActor:
    def __init__(self,inp,state=None,truncate=False):
        self.inp=inp; self.state=state or {}; self.rows=[]; self.values={}; self.truncate=truncate
        self.log=SimpleNamespace(info=lambda *_:None,warning=lambda *_:None)
    async def __aenter__(self): return self
    async def __aexit__(self,*_): return False
    async def get_input(self): return self.inp
    async def open_key_value_store(self,**_): return self
    async def get_value(self,key): return self.state.get(key)
    async def set_value(self,key,value):
        self.state[key]=value
        self.values[key]=value
    async def push_data(self,rows):
        self.rows.extend(rows[:2] if self.truncate else rows)
    async def set_status_message(self,*_,**__): pass

class FixtureATS:
    def __init__(self,*_,**__): pass
    async def fetch(self,a,s):
        for i in range(2500):
            yield {'jobId':str(i),'title':'Engineer' if i%2 else 'Analyst','location':'Berlin' if i%3 else 'Denver','country':None}

def simulate(monkeypatch,inp,state=None,truncate=False):
    actor=FakeActor(inp,state,truncate)
    async def count(): return len(actor.rows)
    monkeypatch.setattr(app,'Actor',actor)
    monkeypatch.setattr(app,'AtsClient',FixtureATS)
    monkeypatch.setattr(app.failsafe,'dataset_count',count)
    async def sleep(delay): pass
    monkeypatch.setattr(app.asyncio,'sleep',sleep)
    asyncio.run(app.main())
    return actor

def test_full_entrypoint_5000_rows_and_duplicate_board(monkeypatch):
    inp={'companies':['greenhouse:one','greenhouse:two','https://boards.greenhouse.io/one'],'onlyNewSinceLastRunKey':'k','maxResults':5000}
    a=simulate(monkeypatch,inp)
    assert len(a.rows)==5000==len(a.state['k'])
    assert a.values['SUMMARY']['totalOutput']==5000
    b=simulate(monkeypatch,inp,a.state)
    assert b.rows==[]

def test_filters_caps_and_monitoring(monkeypatch):
    inp={'companies':['greenhouse:one'],'onlyNewSinceLastRunKey':'k','keywords':['Engineer'],'locations':['DE'],'maxJobsPerCompany':100,'maxResults':80}
    a=simulate(monkeypatch,inp)
    assert len(a.rows)==80==len(a.state['k'])
    assert all(r['title']=='Engineer' and r['country']=='DE' for r in a.rows)
    b=simulate(monkeypatch,{**inp,'maxResults':100},a.state)
    assert len(b.rows)==100
    assert not {r['jobId'] for r in a.rows} & {r['jobId'] for r in b.rows}
    c=simulate(monkeypatch,{'companies':['greenhouse:one'],'onlyNewSinceLastRunKey':'k'},b.state)
    assert len(c.rows)==2320

def test_truncated_delivery_not_marked_seen(monkeypatch):
    inp={'companies':['greenhouse:one','greenhouse:two'],'onlyNewSinceLastRunKey':'k','maxResults':100}
    a=simulate(monkeypatch,inp,truncate=True)
    assert len(a.rows)==2
    assert a.state['k']==[]
    assert a.values['SUMMARY']['deliveryState']=='incomplete'



def test_delayed_dataset_metadata_counts(monkeypatch):
    calls = iter([0, 0, 500])
    sleeps = []
    async def count(): return next(calls)
    async def sleep(delay): sleeps.append(delay)
    monkeypatch.setattr(app.failsafe, 'dataset_count', count)
    monkeypatch.setattr(app.asyncio, 'sleep', sleep)
    assert asyncio.run(app.confirmed_dataset_count(500)) == 500
    assert sleeps == [0.25, 0.5]


def test_metadata_partial_still_not_confirmed(monkeypatch):
    async def count(): return 2
    async def sleep(delay): pass
    monkeypatch.setattr(app.failsafe, 'dataset_count', count)
    monkeypatch.setattr(app.asyncio, 'sleep', sleep)
    assert asyncio.run(app.confirmed_dataset_count(100)) == 2
