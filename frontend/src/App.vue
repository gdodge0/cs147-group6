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
 chart?.setOption({animation:false,grid:{left:55,right:20,bottom:45,top:20},tooltip:{trigger:'axis',valueFormatter:(v:any)=>v===null?'—':`${Number(v).toFixed(1)} °F (bucket average)`},xAxis:{type:'time'},yAxis:{type:'value',name:'°F',scale:true},series:[{type:'line',showSymbol:false,connectNulls:false,data:points,itemStyle:{color:'#2563eb'}}]});
 }catch{error.value='Unable to update.'}finally{busy=false}}
async function action(fn:()=>Promise<void>){try{await fn();error.value=''}catch{error.value='Request failed.'}}
async function navigate(p:string){page.value=p;created.value='';chart?.dispose();chart=undefined;await nextTick();if(p==='Dashboard')await poll();if(p==='API keys')keys.value=await api('keys');if(p==='Users')users.value=await api('users');}
async function createKey(){const result=await api('keys','POST',{label:label.value,...(value.value?{value:value.value}:{})});created.value=result.key||'';label.value='';value.value='';keys.value=await api('keys')}
function resize(){chart?.resize()}
onMounted(async()=>{try{me.value=await api('session');await nextTick();await poll()}catch{}timer=setInterval(poll,2000);window.addEventListener('resize',resize)});
onBeforeUnmount(()=>{clearInterval(timer);chart?.dispose();window.removeEventListener('resize',resize)});
</script>
<template>
<main v-if="!me" class="signin"><h1>Dashboard</h1><p v-if="error || locationError">Access denied or session expired.</p><a href="/api/auth/login">Sign in with UCI</a></main>
<main v-else><header><h1>Dashboard</h1><nav><button v-for="p in ['Dashboard','API keys',...(me.admin?['Users']:[])]" :key="p" :class="{active:page===p}" @click="action(()=>navigate(p))">{{p}}</button><button @click="action(async()=>{await api('auth/logout','POST');me=null;data={};created='';chart?.clear()})">Sign out</button></nav></header>
<p v-if="error" role="alert" class="error">{{error}}</p>
<section v-if="page==='Dashboard'"><div class="reading">{{data.temp==null?'—':Number(data.temp).toFixed(1)}}<span> °F</span></div><p class="muted">{{data.ts?new Date(data.ts*1000).toLocaleString():'No readings'}} <span v-if="data.ts&&now/1000-data.ts>30">· Stale</span></p>
<div class="controls"><label>Range <select v-model="range" @change="poll"><option v-for="r in ['1','24','72','168']" :value="r">{{r==='168'?'7d':r+'h'}}</option><option value="custom">Custom</option></select></label><template v-if="range==='custom'"><label>From <input v-model="start" type="datetime-local" @change="poll"></label><label>To <input v-model="end" type="datetime-local" @change="poll"></label></template></div><div ref="host" class="chart" role="img" aria-label="Temperature history"></div></section>
<section v-if="page==='API keys'"><h2>API keys</h2><form @submit.prevent="action(createKey)"><label>Label<input v-model="label" required maxlength="80"></label><label>Import key (optional)<input v-model="value" type="password" minlength="16" maxlength="256" autocomplete="off"></label><button>Create</button></form><p v-if="created">Copy now: <code>{{created}}</code><button @click="created=''">Dismiss</button></p><div v-for="k in keys" :key="k.id" class="row"><div><strong>{{k.label}}</strong><small>{{k.creator}} · {{new Date(k.created*1000).toLocaleString()}}</small><small>Last used: {{k.last_used?new Date(k.last_used*1000).toLocaleString():'Never'}}</small></div><span v-if="k.revoked">Revoked</span><button v-else @click="action(async()=>{await api('keys/'+k.id,'DELETE');keys=await api('keys')})">Revoke</button></div></section>
<section v-if="page==='Users'"><h2>Users</h2><form @submit.prevent="action(async()=>{await api('users','POST',{email});email='';users=await api('users')})"><label>UCI email<input v-model="email" type="email" required></label><button>Add</button></form><div v-for="u in users" :key="u" class="row"><span>{{u}}</span><button v-if="u!=='gdodge@uci.edu'" @click="action(async()=>{await api('users/'+encodeURIComponent(u),'DELETE');users=await api('users')})">Remove</button></div></section>
</main>
</template>
<script lang="ts">const locationError=new URLSearchParams(location.search).has('error');</script>
