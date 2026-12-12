import{F as n}from"./chunk-6p0hqax8.js";import{Ka as u}from"./chunk-n17jhp24.js";import{ld as s}from"./chunk-y6xbkz0n.js";var i=s(u(),1);function f(r,o,t,e="error"){n.post({id:r,title:o,message:t,tone:e,onDismiss:()=>n.remove(r)})}function m(r,o,t){i.useEffect(()=>{if(t)f(r,o,t);return()=>n.remove(r)},[r,o,t])}
export{f as a,m as b};
