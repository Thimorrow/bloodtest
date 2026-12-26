"""Compare Web events in the native Node environment to the local Node runtime."""


if __package__:
    from .test_events_native import NodeComparison
else:
    from test_events_native import NodeComparison


class WebEvents(NodeComparison):
    def test_node_events(self):
        self.compare(r"""
const scenarios = {
  fields(log) {
    class Bus extends EventTarget {}
    const bus = new Bus()
    const detail = {}
    const e = new CustomEvent("tick", {detail, bubbles:true, cancelable:true, composed:true})
    log(e instanceof Event, e.detail===detail, e.type, e.bubbles, e.cancelable, e.composed)
    log(e.target,e.currentTarget,e.srcElement,e.eventPhase,e.composedPath(),e.isTrusted,e.timeStamp>=0)
    bus.addEventListener("tick", function (event) {
      log(this===bus,event===e,event.target===bus,event.currentTarget===bus,event.srcElement===bus,
          event.eventPhase===Event.AT_TARGET,event.composedPath()[0]===bus,event.composedPath().length)
      event.preventDefault()
      log(event.defaultPrevented,event.returnValue)
    })
    log(bus.dispatchEvent(e),e.target===bus,e.currentTarget,e.composedPath(),e.eventPhase)
    log(Event.NONE, e.CAPTURING_PHASE, Event.AT_TARGET, e.BUBBLING_PHASE)
  },
  ordering(log) {
    const bus=new EventTarget()
    const handle={handleEvent(event){log(event.type,this===handle)}}
    const gone=()=>log("removed")
    function first(e){ log("first"); bus.removeEventListener("x",gone); e.stopPropagation() }
    bus.addEventListener("x",first)
    bus.addEventListener("x",first,{once:true})
    bus.addEventListener("x",gone)
    bus.addEventListener("x",handle,{once:true})
    bus.addEventListener("x",()=>log("passive"),{capture:true})
    const duplicate=()=>log("one left")
    bus.addEventListener("x",duplicate)
    bus.addEventListener("x",duplicate,true)
    bus.removeEventListener("x",duplicate)
    bus.addEventListener("x",e=>e.stopImmediatePropagation())
    bus.addEventListener("x",()=>log("never"))
    bus.dispatchEvent(new Event("x"))
    bus.dispatchEvent(new Event("x"))
  },
  reentrant(log) {
    const bus=new EventTarget()
    bus.addEventListener("x",e=>{
      try {bus.dispatchEvent(e)} catch(err){ log(err.code) }
      bus.dispatchEvent(new Event("x"))
    },{once:true})
    bus.addEventListener("x",()=>log("normal"))
    bus.dispatchEvent(new Event("x"))
  },
  abort(log) {
    const c=new AbortController(), bus=new EventTarget()
    const signal=c.signal
    const one=()=>log("one")
    bus.addEventListener("x",one,{signal})
    signal.addEventListener("abort",e=>log(e instanceof Event,signal instanceof EventTarget,e.target===signal,e.isTrusted))
    bus.dispatchEvent(new Event("x"))
    c.abort()
    bus.dispatchEvent(new Event("x"))
    bus.addEventListener("x",one,{signal})
    bus.dispatchEvent(new Event("x"))
    const removed=new AbortController()
    bus.addEventListener("x",one,{signal:removed.signal})
    bus.removeEventListener("x",one)
    bus.addEventListener("x",one)
    removed.abort()
    bus.dispatchEvent(new Event("x"))
  },
  message(log) {
    const data={count:42}
    const e=new MessageEvent("message",{data,origin:"https://page.test",lastEventId:"id"})
    log(e instanceof Event, e.data===data,e.origin,e.lastEventId,e.source,e.ports.length,Object.isFrozen(e.ports))
    const empty=new MessageEvent("message")
    log(empty.data,empty.origin,empty.lastEventId,empty.source,empty.ports,new CustomEvent("x").detail)
    const close=new CloseEvent("close",{code:1000,reason:"done",wasClean:true})
    log(close instanceof Event,close.type,close.code,close.reason,close.wasClean)
  },
  cancel(log) {
    const bus = new EventTarget()
    bus.addEventListener("x", e => e.preventDefault(),{passive:true})
    const e=new Event("x",{cancelable:true})
    log(bus.dispatchEvent(e),e.defaultPrevented)
    e.returnValue=false
    log(e.defaultPrevented,e.returnValue)
    const regular=new Event("x")
    regular.preventDefault()
    log(regular.defaultPrevented,regular.returnValue)
    for (const action of [()=>new Event(),()=>bus.dispatchEvent({type:"x"}),
      ()=>bus.addEventListener("x",false),()=>bus.addEventListener("x",()=>{},{signal:{}})])
      try {action(); log("accepted")} catch(error) {log(error.name)}
  },
}
""")

    def test_once_promise_and_listener_errors(self):
        self.check("""
          import {once} from 'node:events'
          test('payload',async()=>{
            const bus=new EventTarget()
            const result=once(bus,'message')
            bus.dispatchEvent(new MessageEvent('message',{data:23}))
            expect((await result)[0].data).toBe(23)
          })
        """, passed=1)
        for listener in ("()=>{throw Error('listener failure')}", "async()=>{throw Error('rejection')}"):
            self.check("""
              test('must fail',()=>{
                const bus=new EventTarget()
                bus.addEventListener('x',LISTENER)
                bus.dispatchEvent(new Event('x'))
              })
            """.replace("LISTENER", listener), failed=1)
