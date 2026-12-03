import { BookOpen, CircleHelp, FileSearch, FolderOpen, Layers, Pin, ScanText, Search, X } from "lucide-react";
import { useRef, useState } from "react";
import { useLanguage } from "../i18n";
import { Button } from "./ui/button";

export function HelpDialog() {
  const { t } = useLanguage();
  const dialog = useRef<HTMLDialogElement>(null);
  const [activeTopic, setActiveTopic] = useState(0);
  const topics = [
    {
      icon: Search,
      title: t("Recherche spécifique"),
      paragraphs: [
        t("Posez une question précise sur le dossier actif. Sillage classe les passages les plus pertinents. Vous pouvez limiter la recherche à certaines pièces et régler le nombre de passages examinés et affichés."),
      ],
    },
    {
      icon: FileSearch,
      title: t("Analyse documentaire"),
      paragraphs: [
        t("Demandez un relevé selon vos critères. Sélectionnez des pièces du dossier, déposez des PDF numériques ou des fichiers texte, ou combinez les deux. Les dépôts directs restent dans la session d’analyse. Les constats apparaissent par pièce avec leurs citations."),
        t("Le compteur indique les sections traitées, les erreurs et les citations non localisées. Même lorsque toutes les sections ont été traitées, certains éléments peuvent manquer."),
      ],
    },
    {
      icon: Layers,
      title: t("Général"),
      paragraphs: [
        t("Prenez connaissance du dossier à partir des résumés par thème et par pièce. Consultez la couverture de la synthèse, posez une question sur le dossier et ouvrez les sources pour approfondir."),
        t("L’onglet Chronologie relève les mentions datées des pièces. Chaque entrée cite un passage et n’est pas un fait établi ; filtrez par pièce ou par personne citée et ouvrez la source pour vérifier."),
      ],
    },
    {
      icon: Pin,
      title: t("Carnet"),
      paragraphs: [
        t("Épinglez un résultat de recherche ou un constat d’analyse pour en garder une copie exacte, avec sa pièce et sa page. Donnez-lui un statut (à vérifier, confirmé, contredit, écarté) et ajoutez votre annotation."),
        t("Rédigez des notes, décrivez les protagonistes et leurs variantes de nom, puis reliez-les dans le graphe des relations. Ce que vous écrivez reste distinct des textes générés et n’est jamais modifié par une réindexation. Exportez le carnet en Markdown."),
      ],
    },
    {
      icon: ScanText,
      title: "OCR",
      paragraphs: [
        t("Transcrivez un PDF numérisé ou mixte depuis l’espace OCR. Relisez le texte et les descriptions d’image page par page, corrigez-les, puis choisissez dans quel dossier ajouter la transcription vérifiée à la recherche."),
      ],
    },
    {
      icon: FolderOpen,
      title: t("Dossiers et documents"),
      paragraphs: [
        t("Créez un dossier pour regrouper vos pièces. Importez-y les documents à retrouver dans la recherche. Les menus de gestion permettent de déplacer les pièces et d’archiver ou de restaurer un dossier."),
      ],
    },
    {
      icon: BookOpen,
      title: t("Consulter les sources"),
      paragraphs: [
        t("Ouvrez une citation pour lire le passage dans son contexte, à la page d’origine lorsqu’elle est connue. Lorsqu’une traduction est disponible, comparez-la au texte original dans le lecteur."),
      ],
    },
  ];
  const topic = topics[activeTopic];

  return (
    <>
      <Button type="button" className="desk-help-button" variant="ghost" aria-haspopup="dialog"
        onClick={() => dialog.current?.showModal()}>
        <CircleHelp size={17} aria-hidden="true" />
        {t("Aide")}
      </Button>
      <dialog ref={dialog} className="help-dialog" aria-labelledby="help-title">
        <header className="help-heading">
          <h2 id="help-title">{t("Guide de Sillage")}</h2>
          <form method="dialog">
            <Button type="submit" variant="ghost" size="icon" aria-label={t("Fermer")} title={t("Fermer")}>
              <X size={20} aria-hidden="true" />
            </Button>
          </form>
        </header>
        <div className="help-layout">
          <nav className="help-navigation" aria-label={t("Rubriques")}>
            <p className="help-navigation-label" aria-hidden="true">{t("Rubriques")}</p>
            <ul>
              {topics.map(({ icon: Icon, title }, index) => (
                <li key={title}>
                  <Button type="button" variant="ghost" aria-controls="help-topic"
                    aria-current={index === activeTopic ? "true" : undefined}
                    onClick={() => setActiveTopic(index)}>
                    <Icon size={17} aria-hidden="true" />
                    {title}
                  </Button>
                </li>
              ))}
            </ul>
          </nav>
          <label className="help-topic-picker">
            {t("Rubriques")}
            <select value={activeTopic} aria-controls="help-topic"
              onChange={(event) => setActiveTopic(Number(event.currentTarget.value))}>
              {topics.map(({ title }, index) => <option key={title} value={index}>{title}</option>)}
            </select>
          </label>
          <section id="help-topic" className="help-topic" aria-labelledby="help-topic-title">
            <div className="help-topic-icon"><topic.icon size={22} aria-hidden="true" /></div>
            <h3 id="help-topic-title">{topic.title}</h3>
            {topic.paragraphs.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}
          </section>
        </div>
      </dialog>
    </>
  );
}
