import{F as q}from"./chunk-h9fzdgwd.js";import{Ka as B}from"./chunk-5rg3j872.js";import{ld as z}from"./chunk-6mj2js0g.js";var w=z(B(),1);function C(h,k,j,x="error"){q.post({id:h,title:k,message:j,tone:x,onDismiss:()=>q.remove(h)})}function F(h,k,j){w.useEffect(()=>{if(j)C(h,k,j);return()=>q.remove(h)},[h,k,j])}
export{C as a,F as b};
