import {setText} from './h3c_dom.mjs?v=59dbfd6fe908';
// Shared 24-unit stroke icons for Studio actions and navigation.
const paths={
 video:'M3 5h18v14H3z M3 9h18 M7 5v4 M17 5v4', audio:'M9 18V5l11-2v13 M9 9l11-2 M5 16a3 3 0 1 0 0 6 3 3 0 0 0 0-6 M17 14a3 3 0 1 0 0 6 3 3 0 0 0 0-6',
 text:'M4 5h16 M12 5v15 M8 20h8',plus:'M12 5v14 M5 12h14',trash:'M4 7h16 M9 7V4h6v3 M6 7l1 14h10l1-14 M10 10v8 M14 10v8',
 expand:'M6 9l6 6 6-6',collapse:'M6 15l6-6 6 6',left:'M15 5l-7 7 7 7',right:'M9 5l7 7-7 7',
 duplicate:'M8 8h12v13H8z M16 8V3H3v13h5',undo:'M8 4L3 9l5 5 M3 9h11a7 7 0 0 1 0 14',redo:'M16 4l5 5-5 5 M21 9H10a7 7 0 0 0 0 14',
 history:'M3 12a9 9 0 1 0 3-6 M3 3v6h6 M12 7v5l3 2',new:'M4 3h11l5 5v13H4z M15 3v6h5 M8 15h8 M12 11v8',
 settings:'M4 6h16 M4 12h16 M4 18h16 M8 3v6 M16 9v6 M10 15v6',download:'M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5',
 close:'M6 6l12 12 M18 6L6 18',play:'M7 4l14 8-14 8z',next:'M4 4l12 8-12 8z M20 4v16',all:'M3 5l10 7L3 19z M13 5l10 7-10 7',
 stills:'M3 5h18v15H3z M3 16l6-7 5 5 3-3 4 5 M16 8h1',viewer:'M3 4h18v14H3z M8 22h8 M12 18v4',
 story:'M4 3h16v18H4z M8 7h8 M8 11h8 M8 15h5',cast:'M8 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M2 21v-3a6 6 0 0 1 12 0v3 M16 4a4 4 0 0 1 0 8 M17 15a5 5 0 0 1 5 5v1',
 refs:'M8 3h13v13H8z M3 8v13h13 M10 13l4-4 5 5',prompt:'M4 4h16v13H9l-5 4z M8 8h8 M8 12h6',shots:'M3 5h18v15H3z M3 10h18 M8 5v5 M16 5v5 M10 13l5 3-5 3z',
 takes:'M3 5h14v12H3z M7 21h14V9 M6 9h8 M6 13h5',write:'M4 20h4L19 9l-4-4L4 16z M13.5 6.5l4 4',rewrite:'M20 11a8 8 0 0 0-14.3-4.9 M4 13a8 8 0 0 0 14.3 4.9 M5 3v4h4 M19 21v-4h-4',
 check:'M4 12.5l5 5L20 6.5',shuffle:'M3 7h3.5c2.5 0 3.5 1.2 5 5s2.5 5 5 5H21 M3 17h3.5c1.4 0 2.3-.4 3-1.3 M14.5 8.3c.7-.9 1.6-1.3 3-1.3H21 M18 4l3 3-3 3 M18 14l3 3-3 3',
 save:'M5 3h11l3 3v15H5z M8 3v5h7V3 M8 21v-7h8v7',image:'M3 5h18v14H3z M3 15l5-5 4 4 3-3 6 6 M15.5 9.5h.01',upload:'M12 16V3 M7 8l5-5 5 5 M4 16v5h16v-5',search:'M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14 M15 15l7 7',stop:'M5 5h14v14H5z',sound:'M4 9h4l5-4v14l-5-4H4z M16 9a4 4 0 0 1 0 6 M19 6a8 8 0 0 1 0 12',soundOff:'M4 9h4l5-4v14l-5-4H4z M3 3l18 18',more:'M4 12h2 M11 12h2 M18 12h2',
 motion:'M4 12h12 M12 6l6 6-6 6 M4 6h4 M4 18h4',camera:'M3 7h12v10H3z M15 10l6-3v10l-6-3z',effects:'M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z M19 3v4 M17 5h4',
 light:'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M4.9 4.9l1.4 1.4 M17.7 17.7l1.4 1.4 M4.9 19.1l1.4-1.4 M17.7 6.3l1.4-1.4',
 face:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18 M8 14a5 5 0 0 0 8 0 M9 9h.01 M15 9h.01',link:'M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1 M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1',snap:'M5 3v11a7 7 0 0 0 14 0V3 M5 7h5 M14 7h5 M10 3v11a2 2 0 0 0 4 0V3',
 pause:'M6 5h4v14H6z M14 5h4v14h-4z',rewind:'M11 6l-8 6 8 6z M21 6l-8 6 8 6z',fastForward:'M13 6l8 6-8 6z M3 6l8 6-8 6z',
 stepBack:'M6 5v14 M18 6l-8 6 8 6z',stepFwd:'M18 5v14 M6 6l8 6-8 6z',
 markIn:'M10 4H5v16h5 M13 12h7 M16 9l-3 3 3 3',markOut:'M14 4h5v16h-5 M11 12H4 M8 9l3 3-3 3',
 loop:'M17 2l4 4-4 4 M3 11V9a4 4 0 0 1 4-4h14 M7 22l-4-4 4-4 M21 13v2a4 4 0 0 1-4 4H3',
 scissors:'M6 6a3 3 0 1 0 0 6 3 3 0 0 0 0-6 M6 12a3 3 0 1 0 0 6 3 3 0 0 0 0-6 M20 4L8.12 15.88 M14.47 14.48L20 20 M8.12 8.12L12 12',
 branch:'M6 3v12 M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6 M6 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6 M18 9a9 9 0 0 1-9 9',
 freeze:'M12 3v18 M3 12h18 M5.6 5.6l12.8 12.8 M18.4 5.6L5.6 18.4 M9.5 4.5L12 7l2.5-2.5 M9.5 19.5L12 17l2.5 2.5',
 marker:'M12 3l6 6-6 12-6-12z M12 9h.01',
 eye:'M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6z M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6',
 eyeOff:'M3 3l18 18 M10.6 10.6a3 3 0 0 0 4.2 4.2 M9.9 5.2A10.7 10.7 0 0 1 12 5c6.5 0 10 7 10 7a18.5 18.5 0 0 1-3.3 4.3 M6.6 6.6A18.5 18.5 0 0 0 2 12s3.5 7 10 7c1.6 0 3.1-.4 4.4-1',
 sparkles:'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z M5 3l.6 1.7L7.3 5.3 5.6 6 5 7.7 4.4 6 2.7 5.3l1.7-.6z',
 wand:'M3 21l10-10 M16 3l1.1 2.9L20 7l-2.9 1.1L16 11l-1.1-2.9L12 7l2.9-1.1z M7 5v3 M5.5 6.5h3 M19 15v3 M17.5 16.5h3',
 promote:'M7 17L17 7 M9 7h8v8 M4 20h16',
 layers:'M12 3l9 4.5-9 4.5-9-4.5z M3 12l9 4.5 9-4.5 M3 16.5L12 21l9-4.5',
 pin:'M12 3l2.9 5.9 6.5.9-4.7 4.6 1.1 6.5L12 17.8 6.2 20.9l1.1-6.5L2.6 9.8l6.5-.9z',folder:'M3 6h6l2 2h10v11H3z',archive:'M3 5h18v4H3z M5 9v10h14V9 M10 13h4',chevron:'M6 9l6 6 6-6',restore:'M4 12a8 8 0 1 0 2.3-5.7L4 8.5 M4 4v4.5h4.5',
 addSource:'M3 6h11v13H3z M3 15l4-4 3 3 2-2 2 2 M18 3v6 M15 6h6',unlink:'M15 7l2-2a4 4 0 0 1 5.66 5.66l-2 2 M9 17l-2 2a4 4 0 0 1-5.66-5.66l2-2 M8 2v3 M2 8h3 M16 22v-3 M22 16h-3',
 sections:'M4 4h16v6H4z M4 14h7v6H4z M14 14h6v6h-6z',rawText:'M4 6h16 M4 10h12 M4 14h16 M4 18h10',
 maximize:'M15 3h6v6 M21 3l-7 7 M9 21H3v-6 M3 21l7-7',minimize:'M4 14h6v6 M10 14l-7 7 M20 10h-6V4 M14 10l7-7',
 storyboard:'M3 4h8v7H3z M13 4h8v7h-8z M3 13h8v7H3z M13 13h8v7h-8z',
 panelLeft:'M3 5h18v14H3z M9 5v14',panelRight:'M3 5h18v14H3z M15 5v14',panelBottom:'M3 5h18v14H3z M3 14h18',
 help:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18 M9.5 9.25a2.5 2.5 0 0 1 5 .75c0 1.5-2.5 1.75-2.5 3.25 M12 17h.01',
 lock:'M5 11h14v10H5z M8 11V7a4 4 0 0 1 8 0v4 M12 15v2',
 unlock:'M5 11h14v10H5z M8 11V7a4 4 0 0 1 7.4-2.1 M12 15v2',
 color:'M12 4a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9 M8 11a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9 M16 11a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9',
 scopes:'M3 5h18v14H3z M7 15v-3 M10 15V9 M14 15v-5 M17 15v-2',
};
export function icon(name) {
 const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
 for(const [key,value] of Object.entries({viewBox:'0 0 24 24',width:'18',height:'18',fill:'none',stroke:'currentColor','stroke-width':'1.6','stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true',focusable:'false'}))svg.setAttribute(key,value);
 const path=document.createElementNS('http://www.w3.org/2000/svg','path');path.setAttribute('d',paths[name]??paths.more);svg.append(path);return svg;
}
export function setIconLabel(button,label) {button.title=label;button.setAttribute('aria-label',label);const caption=[...button.children].find(n=>n.classList.contains('h3ci-caption')||n.classList.contains('h3ci-sr'));if(caption)setText(caption,label);}
export function decorateIcon(button,name,label,{text=false}={}) {
 const caption=document.createElement('span');caption.textContent=label;caption.className=text?'h3ci-caption':'h3ci-sr';
 button.replaceChildren(icon(name),caption);button.classList.add('h3ci-button');setIconLabel(button,label);return button;
}
export function iconButton(name,label,action) {
 const button=document.createElement('button');button.type='button';button.className='h3ct-button';button.addEventListener('click',action);return decorateIcon(button,name,label);
}
