/**
 * The pre-paint script, as a string the document entry inlines into `<head>`. Its two halves
 * are independent, so a failure in one doesn't cost the other:
 *
 * 1. The stored theme goes onto `<html data-theme>`. `"system"` follows
 *    `prefers-color-scheme`; anything unrecognized is phosphor.
 * 2. The operator's accent overrides go into a `<style>` element, under the id
 *    `accent-overrides.ts` adopts. Keys must be known tokens and values six-digit hexes:
 *    localStorage is user-writable, and a crafted value could close the rule.
 *
 * It repeats `serializeOverrides`, which it can't import before the bundle exists.
 * `no-flash.test.ts` holds the two to the same output.
 */
export const NO_FLASH_SCRIPT = `(function(){try{var t=localStorage.getItem("hephaestus:theme");var s=window.matchMedia&&window.matchMedia("(prefers-color-scheme: light)").matches?"paper":"phosphor";document.documentElement.dataset.theme=(t==="paper"||t==="phosphor")?t:(t==="system"?s:"phosphor");}catch(e){document.documentElement.dataset.theme="phosphor";}try{var a=JSON.parse(localStorage.getItem("hephaestus:accents")||"{}"),K=/^accent(-(nominal|warn|alert|info|queue|command))?$/,V=/^#[0-9a-f]{6}$/i,M=["phosphor","paper"],css="";M.forEach(function(m){var o=a&&a[m];if(!o||typeof o!=="object")return;var d="";Object.keys(o).forEach(function(k){if(K.test(k)&&typeof o[k]==="string"&&V.test(o[k]))d+="--"+k+":"+o[k]+";";});if(d)css+='html[data-theme="'+m+'"]{'+d+"}";});if(css){var el=document.createElement("style");el.id="heph-accent-overrides";el.textContent=css;document.head.appendChild(el);}}catch(e){}})();`;
