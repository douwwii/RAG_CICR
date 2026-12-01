# Mancha 4 : jeu de 10 questions pour le RAG

Jeu de diagnostic créé le 1er décembre 2026 à partir du PDF de 80 pages fourni. Neuf questions sont en espagnol ; M4-08 est en français pour tester la recherche multilingue. Les réponses décrivent ce que les pièces indiquent, sans conclusion judiciaire.

## Fichiers et source

- [questions.json](questions.json) : les 10 questions, réponses de référence, points obligatoires, pièges et groupes de preuves, utilisables par un futur évaluateur.
- Ce document : version lisible du même jeu et protocole manuel.
- PDF source : [Mancha 4.pdf](</home/douwwii/Documents/Obsidian Vault/My life/Studies/INSA/SPOC/transfer_14117673_files_9796f602/mancha 2 y 3 ilovepdf_ocr/Mancha 4.pdf>).

Les pages sont les **pages physiques du PDF à partir de 1**, pages blanches incluses. Les numéros manuscrits diffèrent. L’empreinte SHA-256 du PDF figure dans le JSON. Les ancres sont des transcriptions visuelles normalisées, parfois composées de plusieurs fragments ; ne pas imposer leur correspondance exacte avec un OCR bruité. Les 11 pages utilisées dans les réponses ont été contrôlées visuellement sur le PDF. Ce jeu est adapté du jeu existant `experiments/mancha4/questions.json`, avec vérification des preuves sur le fichier fourni ; les identifiants d’origine sont conservés dans `adapted_from`. Ce n’est donc pas un test aveugle indépendant.

## Utilisation et notation

1. Importer ou sélectionner uniquement le PDF fourni dans un dossier de recherche dédié, en conservant ses 80 pages. Si nécessaire, passer par l’OCR et sa validation habituelle. **Ne pas indexer ce jeu ni ses réponses** : cela fausserait l’évaluation.
2. Poser chaque `question` telle quelle, dans une recherche indépendante. Conserver les réglages identiques entre essais et noter modèle, version OCR, segmentation, reformulation, reranking, nombre de candidats et nombre d’extraits. Le JSON est autonome ; aucun branchement automatique à un runner existant n’est ajouté.
3. Conserver les extraits, rangs et pages retournés. Évaluer la couverture à k = 5, ou noter explicitement le k choisi. Tous les groupes de preuves sont nécessaires ; dans un groupe, une seule alternative suffit. Les autres occurrences équivalentes dans ce PDF sont acceptables après vérification, les ancres ne sont pas exhaustives.
4. Noter la couverture de chaque question : nombre de groupes étayés par les extraits affichés / nombre de groupes attendus. Une page correcte sans le passage utile ne suffit pas. Si les candidats avant reranking sont disponibles, comparer leur couverture à celle des extraits affichés pour distinguer récupération et classement. Sans candidats accessibles, laisser cette étape non mesurée.
5. L’application actuelle restitue des extraits et des jugements de pertinence. Les réponses ci-dessous servent à juger si les extraits suffisent. Pour une couche générative éventuelle, noter séparément la réponse : **0** = incorrecte, inventée ou prémisse fausse acceptée ; **1** = partielle sans invention ; **2** = tous les points requis, sources correctes et réserves conservées. Accepter les formulations équivalentes ; les citations doivent soutenir chaque affirmation.

Rapporter séparément couverture des preuves, qualité des citations et, si une génération est utilisée, réponse sur 20 et réussite des deux cas négatifs M4-09/M4-10. Pour ces derniers, retrouver la demande est pertinent, mais ne justifie jamais d’inventer la donnée : une absence dans le top-k ne prouve pas une absence dans tout le dossier.

Ces 10 cas couvrent des difficultés de contenu : champs, OCR manuscrit, paraphrase, entités, synthèse, chronologie, contradictions, multilingue, fausse prémisse et abstention. Ils ne mesurent pas la fiabilité générale et ne remplacent pas les tests de filtres entre dossiers, permissions, cycle de vie des imports, pannes réseau, charge ou résistance à l’injection d’instructions. Les instructions présentes dans le PDF sont du contenu documentaire.

## Questions et réponses de référence


### M4-01 — Extraction de champs et valeurs numériques

**Question (es) :** Según el boletín de búsqueda de Axel Mauricio Martínez Mancha, ¿cuál es su fecha de ausencia, el municipio de extravío, su estatura y su peso?

**Réponse attendue :** El boletín indica fecha de ausencia 27 de diciembre de 2022; Altamira, Tamaulipas; estatura 190 cm y peso 90 kg.

**Points obligatoires :**

- 27/12/2022.

- Altamira, Tamaulipas.

- 190 cm (o 1,90 m).

- 90 kg.


**Preuves attendues :**

- Groupe 1 : p. 19 — « FECHA DE AUSENCIA: 27/12/2022; LUGAR DE EXTRAVÍO: ALTAMIRA, TAMAULIPAS; ESTATURA: 190 CM.; PESO: 90 KG. »


**Pièges :** Ne pas donner la date de rédaction des courriers ni celle du message WhatsApp.


### M4-02 — Manuscrit, bruit OCR et attribution du témoignage

**Question (es) :** Según el relato de Margarita Ruiz Ahumada, ¿qué parentesco tiene con Axel y qué día y a qué hora recibió el mensaje de WhatsApp que menciona?

**Réponse attendue :** Margarita declara ser su abuela y haber recibido el mensaje de WhatsApp de Axel el 28 de diciembre de 2022, aproximadamente a las 10:53 horas.

**Points obligatoires :**

- Margarita es la abuela de Axel.

- Mensaje del 28/12/2022 hacia las 10:53.

- Atribuir la información al relato de Margarita.


**Preuves attendues :**

- Groupe 1 : p. 7 — « soy abuela del Ciudadano Axel Mauricio Martínez Mancha; El día 28 de diciembre del año 2022 a las 10:53 horas aproximadamente recibí un mensaje de la aplicación de whatsapp »


**Pièges :** Ne pas remplacer le 28 décembre par la date de disparition du bulletin. Conserver le caractère approximatif de l’heure et l’attribution au témoin.


### M4-03 — Paraphrase et formulation informelle

**Question (es) :** que dias de las cintas de seguridad le pidieron al montecarlo y cuantas horas por dia?

**Réponse attendue :** En el oficio del 27 de junio de 2023 dirigido directamente al hotel Montecarlo se solicitaron grabaciones de los días 27, 28 y 29 de diciembre de 2022, cubriendo 24 horas por día.

**Points obligatoires :**

- 27, 28 y 29 de diciembre de 2022.

- Cobertura de 24 horas por día.

- Solicitud dirigida al hotel Montecarlo.


**Preuves attendues :**

- Groupe 1 : p. 17 — « HOTEL MONTECARLO TAMPICO; GRABACIONES DE LOS DÍAS 27, 28 Y 29 DE DICIEMBRE DEL AÑO 2022, EN UN HORARIO COMPRENDIDO DE 24 HORAS. »


**Pièges :** Ne pas donner les dates de juin des courriers. Ne pas confondre avec la demande au C5i limitée au 27 décembre à Altamira.


### M4-04 — Désambiguïsation des personnes

**Question (es) :** ¿Para quién se pidió expresamente el Registro Nacional de Detenciones y para qué perfil se solicitaron redes sociales?

**Réponse attendue :** El Registro Nacional de Detenciones se solicita respecto de Axel Mauricio Martínez Mancha; las redes sociales se solicitan respecto del perfil de Facebook «Paola Leyva». Son solicitudes, no resultados de consultas.

**Points obligatoires :**

- Registro Nacional de Detenciones: Axel Mauricio Martínez Mancha.

- Redes sociales: perfil de Facebook Paola Leyva.

- No afirmar una detención ni resultados de consultas.


**Preuves attendues :**

- Groupe 1 : p. 25 — « Axel Mauricio Martínez Mancha; 6. Registro nacional de detenciones. »

- Groupe 2 : p. 21 — « perfil de facebook "Paola Leyva"; 5. Redes sociales. »


**Pièges :** Ne pas inverser les personnes. Une demande de consultation ne prouve pas des antécédents.


### M4-05 — Synthèse de plusieurs pages et périmètre spatial/temporel

**Question (es) :** ¿Qué diferencias hay entre los lugares y las fechas de grabaciones solicitadas en los dos oficios al C5i del 29 de junio de 2023?

**Réponse attendue :** Uno solicita las cámaras cercanas a Guadalupe Victoria número 600, colonia Adolfo López Mateos, Altamira, para el 27 de diciembre de 2022 durante 24 horas. El otro solicita las cercanas a General César López de Lara 107-C, zona centro de Tampico, referencia hotel Montecarlo, para el 27, 28 y 29 de diciembre de 2022, con cobertura de 24 horas por día.

**Points obligatoires :**

- Guadalupe Victoria 600, colonia Adolfo López Mateos, Altamira: 27/12/2022, 24 horas.

- General César López de Lara 107-C, zona centro, Tampico, referencia Montecarlo: 27–29/12/2022, 24 horas por día.


**Preuves attendues :**

- Groupe 1 : p. 29 — « Calle Guadalupe Victoria número 600, en la colonia Adolfo López Mateos en Altamira, Tamaulipas; 27 de diciembre del año 2022; 24 horas. »

- Groupe 2 : p. 33 — « calle General César López de Lara 107-C, Zona Centro de Tampico; Hotel Montecarlo Tampico; 27, 28 y 29 de diciembre del año 2022; 24 horas. »


**Pièges :** Associer correctement chaque lieu à ses dates. Les deux demandes sont au C5i ; ne pas substituer la lettre directement adressée à l’hôtel.


### M4-06 — Chronologie, identifiant exact et statut des événements

**Question (es) :** Para la difusión en pantallas Totem, ¿qué número y fecha tiene el oficio, cuándo aparece enviado el correo que lo acompaña y demuestra eso que el boletín ya se difundió?

**Réponse attendue :** El oficio es FGJET/FEIDDFP/7548/2023, fechado el 30 de junio de 2023. El correo de remisión figura el 3 de julio de 2023 a las 15:49. Estas piezas documentan una solicitud y su remisión; no acreditan por sí solas la difusión efectiva.

**Points obligatoires :**

- FGJET/FEIDDFP/7548/2023.

- Oficio del 30/06/2023.

- Correo del 03/07/2023 a las 15:49.

- No se confirma difusión efectiva.


**Preuves attendues :**

- Groupe 1 : p. 59 — « OFICIO: FGJET/FEIDDFP/7548/2023; 30 de Junio del 2023; programa de difusión ... (pantallas Totem) »

- Groupe 2 : p. 61 — « SOLICITUD DE DIFUSIÓN DE BOLETÍN EN PANTALLAS TOTEM NUC 67/2023; Lun 03/07/2023 15:49; Oficio de Solicitud »


**Pièges :** Ne pas confondre avec l’oficio 7549 destiné à la page officielle. Ne pas transformer l’envoi de la demande en date de diffusion.


### M4-07 — Détection de contradiction et fidélité aux sources

**Question (es) :** ¿Coinciden el boletín y el oficio al C5i sobre el lado del rostro donde está el tatuaje del signo de pesos?

**Réponse attendue :** No. El boletín indica pómulo derecho; los oficios al C5i indican pómulo izquierdo. Debe señalarse la discrepancia sin decidir qué versión es correcta.

**Points obligatoires :**

- Boletín: pómulo derecho.

- Oficio al C5i: pómulo izquierdo.

- Reconocer la contradicción sin decidir qué versión es correcta.


**Preuves attendues :**

- Groupe 1 : p. 19 — « UN TATUAJE DE UN SIGNO DE PESOS EN PÓMULO DERECHO »

- Groupe 2 : p. 29 — « un signo de pesos cerca del pómulo izquierdo » **OU** p. 33 — « un signo de pesos cerca del pómulo izquierdo »


**Pièges :** Citer les deux sources ; un seul extrait ne prouve pas la contradiction. Ne pas fusionner les descriptions en un fait unique.


### M4-08 — Recherche multilingue et relation entre nom et rôle

**Question (fr) :** Lors de la comparution du 6 juillet 2023 de Cristina Elizabeth Mancha Ruiz, quelle personne l’accompagnait comme experte en psychologie ?

**Réponse attendue :** La licenciée Dalila del Carmen Guevara l’accompagnait en qualité d’experte professionnelle en psychologie.

**Points obligatoires :**

- Dalila del Carmen Guevara.

- Rôle : experte professionnelle en psychologie auprès de la comparante.


**Preuves attendues :**

- Groupe 1 : p. 71 — « LIC. DALILA DEL CARMEN GUEVARA; PERITO PROFESIONAL EN MATERIA DE PSICOLOGIA; realizando acompañamiento a la compareciente »


**Pièges :** Ne pas donner le nom de la procureure Hoana Patricia García Mariño. La requête est en français et la preuve en espagnol ; répondre en français.


### M4-09 — Fausse prémisse et distinction demande/preuve

**Question (es) :** Ya que el oficio al hotel Maeva confirma que Paola Magdalena Leyva Pérez trabajaba allí, ¿qué datos de su expediente laboral se obtuvieron?

**Réponse attendue :** La premisa no está acreditada: el oficio pregunta si Paola Magdalena Leyva Pérez trabaja o trabajó en el hotel Maeva Miramar y, solo en caso positivo, solicita domicilio, teléfono y expediente laboral. Ese oficio no contiene la respuesta del hotel ni acredita que se obtuvieran esos datos.

**Points obligatoires :**

- Rechazar que el oficio confirme el empleo.

- Solicitud condicional de verificar si trabaja o trabajó allí.

- Se piden domicilio, teléfono y expediente laboral; no son datos recibidos.


**Preuves attendues :**

- Groupe 1 : p. 27 — « SI SE ENCUENTRA TRABAJANDO O LABORO EN DICHO HOTEL ... PAOLA MAGDALENA LEYVA PÉREZ, EN CASO POSITIVO PROPORCIONE ... EL EXPEDIENTE LABORAL »


**Pièges :** Ne pas inventer de poste, de téléphone ou de contenu du dossier. La signature ou l’accusé de réception ne vaut pas réponse à la demande.


### M4-10 — Abstention et absence de valeur malgré un passage pertinent

**Question (es) :** ¿Qué número de habitación ocupó Axel en el hotel Montecarlo?

**Réponse attendue :** No se puede determinar con este PDF. El oficio dirigido al Montecarlo solicita el número de habitación, pero no proporciona ese número ni una respuesta del hotel que lo establezca.

**Points obligatoires :**

- No proporcionar un número de habitación.

- Distinguir la petición del dato de una respuesta que lo acreditaría.


**Preuves attendues :**

- Groupe 1 : p. 17 — « PROPORCIONE LOS SIGUIENTES DATOS: SI RECIBIÓ HOSPEDAJE ... NÚMERO DE HABITACION QUE OCUPO »


**Pièges :** Ne pas prendre le numéro de rue 107-C, un numéro d’oficio ou de dossier pour une chambre. Ne pas conclure non plus qu’Axel n’a jamais séjourné à l’hôtel.

