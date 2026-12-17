"""Exercise the published renderer, including weeks with only SYSWARN coverage."""
import subprocess
import unittest
from pathlib import Path


class PressureUI(unittest.TestCase):
    def test_notice_only_navigation_and_uncertain_outcome(self):
        page = Path(__file__).resolve().parents[1] / 'web' / 'index.html'
        script = r'''
const assert = require('node:assert/strict');
const html = require('fs').readFileSync(process.argv[1], 'utf8');
const code = html.slice(html.indexOf('  function displayYear()'), html.indexOf('  function display(index)'));
const display = new Function('d','chart','finite','esc','clock','day','gw','tone','pct','maxAt',code+';displayYear();');
const empty = {start:'2026-11-16',worst:null,notices:[]};
const notice = {date:'2026-11-27', in_force:null, windows:[{start:'2026-11-27T14:00:00Z',end:'2026-11-27T20:00:00Z',in_force:null,shortfall:1780,at_start:null}]};
const missing = {start:'2026-11-23',worst:null,notices:[notice]};
const ok = {start:'2026-11-30',notices:[],worst:{date:'2026-12-02',demand_mw:40,spare_mw:10,use_pct:80,level:'Below watch'}};
for (const weeks of [[empty,missing,ok],[empty,missing]]) {
  const bars=weeks.map(()=>({setAttribute(){},focus(){}})), steps=[{},{}], nodes={'#pperiod':{},'#pvalues':{}};
  const chart={querySelectorAll:s=>s==='.pbar'?bars:s==='.pstep'?steps:[],querySelector:s=>nodes[s]};
  const y={weeks,days:weeks.length-2,expected:365,start:empty.start,end:'2026-12-06',notices_complete:false,
    counts:{'No surplus':0,Tight:0,Watch:0}};
  display({power_history:{past_year:y}},chart,n=>Number.isFinite(n)?n:null,String,x=>x.slice(11,16),String,String,String,String,
    (a,f)=>a.reduce((best,w,i)=>f(w)>f(a[best])?i:best,0));
  const buttons=chart.innerHTML.match(/<button [^>]*class="pbar[^>]*>/g);
  assert.ok(buttons && !buttons[1].includes('disabled'), 'notice-only week must be selectable');
  assert.ok(buttons[0].includes('disabled'));
  if(weeks.length===3){assert.equal(steps[0].disabled,false);steps[0].onclick();}
  assert.match(nodes['#pvalues'].innerHTML,/forecast unavailable/i);
  assert.match(nodes['#pvalues'].innerHTML,/14:00.*20:00/);
  assert.match(nodes['#pvalues'].innerHTML,/unconfirmed/i);
  assert.doesNotMatch(nodes['#pvalues'].innerHTML,/cancelled before|came into force/i);
  assert.equal(steps[0].disabled,true);
  if(weeks.length===3){steps[1].onclick();assert.match(nodes['#pperiod'].innerHTML,/2 Dec/);}
}
'''
        result = subprocess.run(['node', '-e', script, str(page)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
