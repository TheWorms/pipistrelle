// Pleine page mémorisée : appliquée avant l'affichage pour éviter un éclair. Le thème, lui, vient des réglages
// (attribut data-theme posé par le serveur) ; l'ancien choix fait dans ce navigateur est oublié.
try{localStorage.removeItem("pipistrelle-theme");if(localStorage.getItem("pipistrelle-pleine")==="1")document.documentElement.classList.add("pleine")}catch(e){}
