# Struttura e Specifiche: Episteme Debate Map (Scientific Realism)

Il file `scientific-realism.yaml` utilizza uno schema orientato ai grafi per mappare il dibattito filosofico. La struttura è divisa in entità (nodi) e logiche di connessione (relazioni).

## 1. Chiavi Principali (Nodi del Grafo)

* **`debate`**: Contiene i metadati del progetto (`id`, `name`, `debate_matter`, `summary`, `historical_context`).
* **`core_concepts`**: Definizioni dei pilastri filosofici (`id`, `name`, `definition`).
* **`core_questions`**: Domande epistemologiche centrali (`id`, `text`, `concerns`).
* **`authors`**: Anagrafica dei filosofi (`id`, `name`, `birth`, `death`, `wikipedia_title`, `wikidata_id`, `affiliation`).
* **`positions`**: Le diverse scuole di pensiero (`id`, `name`, `wikipedia_title`, `summary`, `debate_matter_response`, `debate_matter_note`, `authors`, `founding_papers`).
* **`claims`**: Le affermazioni (tesi) specifiche (`id`, `text`).
* **`arguments`**: I ragionamenti inferenziali (`id`, `name`, `description`).
* **`key_challenges`**: Obiezioni esterne (`id`, `name`, `author`, `founding_paper`, `description`).
* **`relations`**: La mappa delle connessioni tra tutti i nodi sopra elencati.

## 2. Specifiche delle Relazioni

| Tipo di Relazione | Direzione (Da -> A) | Descrizione Logica |
| :--- | :--- | :--- |
| **HOLDS** | Posizione -> Claim | La posizione è impegnata a sostenere tale tesi. |
| **ADVANCES** | Posizione -> Argument | La posizione propone questo argomento. |
| **SUPPORTS** | Argument -> Claim | L'argomento fornisce prova logica per il claim. |
| **IS_PREMISE_OF** | Claim -> Argument | Il claim funge da premessa per l'argomento. |
| **RESPONDS_TO** | Claim -> CoreQuestion | Il claim tenta di rispondere alla domanda posta. |
| **CONCERNS** | Posizione -> CoreConcept | La posizione interpreta un concetto chiave. |
| **CHALLENGES** | Challenge -> Position | La sfida mira a confutare la posizione. |
| **ADDRESSES** | Position -> Challenge | La posizione tenta di rispondere alla sfida. |
| **DISAGREES_WITH** | Claim -> Claim | Conflitto diretto tra due tesi. |
| **REFRAMES** | Claim -> Claim | Ridefinizione di un claim precedente. |
| **AGREES_WITH** | Claim -> Claim | Convergenza di vedute. |
| **CRITIQUES** | Position -> Position | Critica diretta tra posizioni. |
| **RADICALIZES** | Position -> Position | Estremizzazione di una tesi. |