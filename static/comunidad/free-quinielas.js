// No token is copied between applications; Quinielas uses its native sign-in.
(()=>{'use strict';const local=['localhost','127.0.0.1'].includes(location.hostname);document.querySelectorAll('[data-free-quinielas]').forEach(a=>{a.href=local?'http://127.0.0.1:5173/quinielas/':'/quinielas/';});})();
