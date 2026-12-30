// 用合成采样覆盖重采样与权限延迟，不访问物理麦克风。
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {runInNewContext} from 'node:vm'

for (const sampleRate of [16000,44100,48000]) {
  let processor
  const chunks=[]
  runInNewContext(readFileSync(new URL('./pcm.js',import.meta.url),'utf8'),{
    sampleRate, AudioWorkletProcessor: class {},
    registerProcessor: (_,ctor) => {processor=new ctor()}
  })
  processor.port={postMessage:chunk=>chunks.push(Buffer.from(chunk))}
  for(let n=0;n<sampleRate;n+=128)
    processor.process([[new Float32Array(Math.min(128,sampleRate-n)).fill(-.5)]])
  assert.equal(chunks.length,50)
  for(const block of chunks) {
    assert.equal(block.length,640)
    assert.equal(block.readInt16LE(0),-16384)
  }
}

const button={dataset:{mic:'dictate'},classList:{add(){},remove(){}},setPointerCapture(){}}
const note={},handlers={}
let grant,ws,node,stops=0
const track={stop(){stops++}}
const stream={getTracks:()=>[track],getAudioTracks:()=>[track]}
const input=readFileSync(new URL('./mic.js',import.meta.url),'utf8').replace('export function','function')
runInNewContext(input,{
  document:{body:{classList:{contains:()=>true}},querySelector:()=>note,querySelectorAll:()=>[button],addEventListener(){}},
  location:{host:'127.0.0.1:17843'},
  window:{AudioWorkletNode:true,addEventListener:(name,cb)=>{handlers[name]=cb}},
  navigator:{mediaDevices:{getUserMedia:()=>new Promise(resolve=>{grant=resolve})}},
  AudioContext:class {
    audioWorklet={addModule(){}}
    resume(){}
    createMediaStreamSource(){return {connect(){}}}
    async close(){}
  },
  WebSocket:class {
    static OPEN=1
    constructor(){ws=this}
    readyState=1
    bufferedAmount=0
    sent=[]
    send(x){this.sent.push(x)}
    close(){this.closed=true}
  },
  AudioWorkletNode:class {constructor(){node=this}port={};connect(){}},
  setTimeout,clearTimeout
})
const down=()=>button.onpointerdown({isPrimary:true,preventDefault(){}})
const allow=async()=>{grant(stream);await new Promise(resolve=>setImmediate(resolve))}
down()
button.onpointerup()
await allow()
assert.equal(stops,1)
assert.equal(ws,undefined)
down()
await allow()
ws.onopen()
node.port.onmessage({data:'audio'})
button.onpointerup()
node.port.onmessage({data:'late'})
assert.deepEqual(ws.sent,['dictate','audio','release'])
assert.equal(stops,2)
handlers.blur()
assert(ws.closed)
down()
await allow()
handlers.pagehide()
assert.equal(stops,3)
assert(ws.closed)
console.log('通过三种采样率、迟到授权、松开断麦、忽略尾帧和离开取消')
