<script setup lang="ts">
import {ref,onMounted,onBeforeUnmount,nextTick} from 'vue';
import * as echarts from 'echarts/core';
import {LineChart} from 'echarts/charts';
import {GridComponent,TooltipComponent} from 'echarts/components';
import {CanvasRenderer} from 'echarts/renderers';
echarts.use([LineChart,GridComponent,TooltipComponent,CanvasRenderer]);
const me=ref<any>(null),page=ref('Dashboard'),error=ref(''),data=ref<any>({}),keys=ref<any[]>([]),users=ref<string[]>([]),label=ref(''),value=ref(''),created=ref(''),email=ref(''),range=ref('24'),start=ref(''),end=ref(''),host=ref<HTMLElement>(),now=ref(Date.now());
let chart:echarts.ECharts|undefined,timer:ReturnType<typeof setInterval>,busy=false;
async function api(path:string,method='GET',body?:unknown){
 const r=await fetch('/api/'+path,{method,headers:{'Content-Type':'application/json','x-csrf-token':me.value?.csrf||''},body:body===undefined?undefined:JSON.stringify(body),signal:AbortSignal.timeout(5000)});
 if(r.status===401||r.status===403){me.value=null;data.value={};keys.value=[];users.value=[];created.value='';chart?.clear();}
 if(!r.ok)throw Error('Request failed.');return r.json();
}
async function poll(){if(!me.value||busy)return;busy=true;now.value=Date.now();try{
 const to=range.value==='custom'?new Date(end.value).getTime()/1000:Date.now()/1000;
 const from=range.value==='custom'?new Date(start.value).getTime()/1000:to-Number(range.value)*3600;
 if(!Number.isFinite(from+to)||from>=to)throw Error();
 data.value=await api(`v1/dashboard?from=${from}&to=${to}`);error.value='';
 if(host.value&&!chart)chart=echarts.init(host.value);
 const points:any[]=[];let previous:number|undefined;
 for(const p of data.value.points){if(previous!==undefined&&p.ts-previous>Math.max(30,(to-from)/1000*1.5))points.push([(previous+0.001)*1000,null]);points.push([p.ts*1000,p.temp,p.count]);previous=p.ts;}
 chart?.setOption({animation:false,textStyle:{fontFamily:'system-ui, sans-serif',color:'#687386'},grid:{left:48,right:16,bottom:30,top:24},tooltip:{trigger:'axis',valueFormatter:(v:any)=>v===null?'—':`${Number(v).toFixed(1)} °F (bucket average)`},xAxis:{type:'time',axisLine:{lineStyle:{color:'#dce1e8'}},axisTick:{show:false},axisLabel:{hideOverlap:true}},yAxis:{type:'value',name:'°F',scale:true,splitLine:{lineStyle:{color:'#edf0f4'}}},series:[{type:'line',showSymbol:false,connectNulls:false,data:points,lineStyle:{width:2},itemStyle:{color:'#315e9e'}}]});
 }catch{error.value='Unable to update.'}finally{busy=false}}
async function action(fn:()=>Promise<void>){try{await fn();error.value=''}catch{error.value='Request failed.'}}
async function navigate(p:string){page.value=p;created.value='';chart?.dispose();chart=undefined;await nextTick();if(p==='Dashboard')await poll();if(p==='API keys')keys.value=await api('keys');if(p==='Users')users.value=await api('users');}
async function createKey(){const result=await api('keys','POST',{label:label.value,...(value.value?{value:value.value}:{})});created.value=result.key||'';label.value='';value.value='';keys.value=await api('keys')}
function resize(){chart?.resize()}
onMounted(async()=>{try{me.value=await api('session');await nextTick();await poll()}catch{}timer=setInterval(poll,2000);window.addEventListener('resize',resize)});
onBeforeUnmount(()=>{clearInterval(timer);chart?.dispose();window.removeEventListener('resize',resize)});
</script>
<template>
  <main v-if="!me" class="signin">
    <div class="signin-panel">
      <h1>Dashboard</h1>
      <p v-if="error || locationError" class="error">Access denied or session expired.</p>
      <a class="button primary" href="/api/auth/login">Sign in with UCI</a>
    </div>
  </main>
  <main v-else class="app-shell">
    <header class="app-header">
      <h1>Dashboard</h1>
      <button class="quiet" @click="action(async()=>{await api('auth/logout','POST');me=null;data={};created='';chart?.clear()})">Sign out</button>
    </header>
    <nav class="navigation" aria-label="Main navigation">
      <button v-for="p in ['Dashboard','API keys',...(me.admin?['Users']:[])]" :key="p" :class="{active:page===p}" :aria-current="page===p?'page':undefined" @click="action(()=>navigate(p))">{{p}}</button>
    </nav>
    <p v-if="error" role="alert" class="error">{{error}}</p>
    <section v-if="page==='Dashboard'" class="panel dashboard-panel">
      <div class="measurement-grid">
        <div v-for="metric in [{label:'Temperature',field:'temp',timestamp:'ts',unit:'°F'},{label:'Humidity',field:'humidity',timestamp:'humidity_ts',unit:'% RH'}]" :key="metric.field" class="measurement" :data-metric="metric.field">
          <h2>{{metric.label}}</h2>
          <div class="reading">{{data[metric.field]==null?'—':Number(data[metric.field]).toFixed(1)}}<span> {{metric.unit}}</span></div>
          <div class="measurement-meta">
            <span v-if="data[metric.timestamp]!=null&&now/1000-data[metric.timestamp]>30" class="status stale">Stale</span>
            <span class="muted">{{data[metric.timestamp]!=null?'Updated '+new Date(data[metric.timestamp]*1000).toLocaleString():'No readings'}}</span>
          </div>
        </div>
      </div>
      <div class="chart-section">
        <div class="chart-toolbar">
          <h2>History</h2>
          <label class="range-control">Range <select v-model="range" @change="poll"><option v-for="r in ['1','24','72','168']" :value="r">{{r==='168'?'7 days':r+' hours'}}</option><option value="custom">Custom</option></select></label>
        </div>
        <div v-if="range==='custom'" class="date-controls">
          <label>From <input v-model="start" type="datetime-local" @change="poll"></label>
          <label>To <input v-model="end" type="datetime-local" @change="poll"></label>
        </div>
        <div ref="host" class="chart" role="img" aria-label="Temperature history"></div>
      </div>
    </section>
    <section v-if="page==='API keys'" class="panel">
      <div class="panel-heading"><h2>API keys</h2></div>
      <form class="management-form" @submit.prevent="action(createKey)">
        <label>Label<input v-model="label" required maxlength="80"></label>
        <label>Import key <span class="optional">Optional</span><input v-model="value" type="password" minlength="16" maxlength="256" autocomplete="off"></label>
        <button class="primary">Create key</button>
      </form>
      <div v-if="created" class="created-key">
        <div><strong>Copy your key</strong><code>{{created}}</code></div>
        <button @click="created=''">Dismiss</button>
      </div>
      <div class="record-list">
        <p v-if="!keys.length" class="empty-state">No API keys</p>
        <div v-for="k in keys" :key="k.id" class="row">
          <div class="record-details"><strong>{{k.label}}</strong><small>{{k.creator}} · {{new Date(k.created*1000).toLocaleString()}}</small><small>Last used: {{k.last_used?new Date(k.last_used*1000).toLocaleString():'Never'}}</small></div>
          <span v-if="k.revoked" class="status">Revoked</span>
          <button v-else class="danger" @click="action(async()=>{await api('keys/'+k.id,'DELETE');keys=await api('keys')})">Revoke</button>
        </div>
      </div>
    </section>
    <section v-if="page==='Users'" class="panel">
      <div class="panel-heading"><h2>Users</h2></div>
      <form class="management-form user-form" @submit.prevent="action(async()=>{await api('users','POST',{email});email='';users=await api('users')})">
        <label>UCI email<input v-model="email" type="email" required></label><button class="primary">Add user</button>
      </form>
      <div class="record-list">
        <div v-for="u in users" :key="u" class="row">
          <span class="record-details">{{u}}</span><span v-if="u==='gdodge@uci.edu'" class="status">Admin</span>
          <button v-else class="danger" @click="action(async()=>{await api('users/'+encodeURIComponent(u),'DELETE');users=await api('users')})">Remove</button>
        </div>
      </div>
    </section>
  </main>
</template>
<script lang="ts">const locationError=new URLSearchParams(location.search).has('error');</script>
