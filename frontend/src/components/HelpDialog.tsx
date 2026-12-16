import { Activity, BookOpen, CircleHelp, Compass, FolderOpen, NotebookPen, ScanText, Search, X } from "lucide-react";
import { useRef, useState } from "react";
import { useLanguage } from "../i18n";
import { Button } from "./ui/button";

export function HelpDialog() {
  const { t } = useLanguage();
  const dialog = useRef<HTMLDialogElement>(null);
  const [activeTopic, setActiveTopic] = useState(0);
  const topics = [
    {
      icon: Compass,
      title: t("Premiers pas"),
      paragraphs: [
        t("1. Créez un dossier pour l’affaire, puis importez un dossier complet ou des pièces depuis l’onglet « Pièces ». Les scans et les photos sont transcrits automatiquement."),
        t("2. Dans « Rechercher », posez une question en langage courant. Ouvrez chaque passage avec « Voir dans le document » pour le vérifier dans la pièce d’origine."),
        t("3. Épinglez ce qui compte : le passage est copié mot pour mot dans le carnet, avec sa pièce et sa page. Donnez-lui un statut et votre annotation."),
        t("4. Le journal du carnet garde automatiquement la trace de chaque recherche. Exportez un rapport imprimable quand vous devez rendre compte."),
      ],
    },
    {
      icon: Search,
      title: t("Rechercher"),
      paragraphs: [
        t("Choisissez le type de recherche. « Sens » retrouve les passages qui traitent du sujet, « Mot exact » toutes les occurrences d’un mot ou d’un numéro, « Sens + mot exact » combine les deux. L’analyse automatique indique si chaque passage répond à la question. Vous pouvez limiter la recherche à certaines pièces."),
        t("La recherche rapide ne fait pas appel à l’analyse automatique : elle répond en quelques secondes, en classant les passages par proximité de sens. Utilisez-la si l’analyse est lente ou injoignable."),
        t("« Relevé complet » lit en entier chaque pièce cochée et en tire tout ce qui répond (par exemple toutes les mentions d’un véhicule), avec la citation exacte ; comptez plusieurs minutes par longue pièce. Sous les résultats d’une recherche, « Lire ces pièces en entier » prépare un relevé sur les pièces trouvées. Un fichier extérieur peut être ajouté pour ce seul relevé."),
      ],
    },
    {
      icon: BookOpen,
      title: t("Vue d’ensemble"),
      paragraphs: [
        t("La synthèse résume le dossier par thème et par pièce. Chaque affirmation renvoie à ses sources, que vous pouvez ouvrir ou épingler."),
        t("La chronologie relève les dates citées dans les pièces. Ce sont des mentions, pas des faits établis : épinglez-les, faites-en des événements du carnet, et rattachez les noms cités à vos protagonistes."),
      ],
    },
    {
      icon: NotebookPen,
      title: t("Carnet"),
      paragraphs: [
        t("Passages : copies exactes des extraits épinglés, avec leur statut (à vérifier, confirmé, contredit, écarté) et votre annotation. Vous pouvez aussi épingler un texte sélectionné dans le lecteur."),
        t("Notes, protagonistes et liens, événements : ce que vous écrivez reste distinct des textes générés et n’est jamais modifié par Sillage."),
        t("Noms relevés et profils : après chaque import, Sillage relève les personnes, organisations et lieux nommés dans les pièces. Ouvrez un profil pour voir où le nom apparaît et ce que les pièces en disent, citation à l’appui. « Ajouter au carnet » en fait un protagoniste que vous complétez : rôle, variantes, passages, relations. Deux fiches ne sont jamais réunies sans vous."),
        t("Journal : chaque recherche, analyse et question est notée avec les passages proposés à ce moment-là. « Reposer la question » permet de la relancer."),
        t("Exporter : rapport imprimable (ou PDF), texte Markdown, ou copie de sauvegarde complète à conserver en lieu sûr."),
      ],
    },
    {
      icon: ScanText,
      title: t("Pièces et transcription"),
      paragraphs: [
        t("L’onglet « Pièces » importe un dossier complet (PDF, bureautique, photos, courriels), montre l’avancement et ce qui reste à régler, et ouvre la fiche de chaque pièce : résumé, pages, images et liens."),
        t("Les scans et les photos sont transcrits automatiquement et indexés tout de suite, avec la mention « OCR non relu ». Dans l’onglet « Pages » de la fiche, comparez l’original et le texte, corrigez si besoin, puis marquez la page relue."),
        t("L’audio est transcrit automatiquement. Depuis un résultat, le lecteur se place au passage trouvé. Dans « Transcription », vous pouvez réécouter, corriger et publier."),
      ],
    },
    {
      icon: FolderOpen,
      title: t("Dossiers et pièces"),
      paragraphs: [
        t("Le bouton ⚙ d’un dossier permet de le renommer, de choisir la langue principale de ses pièces, de l’archiver ou de le supprimer. Dans l’onglet « Pièces », le menu ⋯ d’une pièce, ou la sélection de plusieurs pièces, permet de les ranger, de les déplacer ou de les supprimer."),
        t("Sillage se souvient du dossier et de l’onglet ouverts : vous reprenez là où vous vous étiez arrêté."),
      ],
    },
    {
      icon: Activity,
      title: t("Services distants"),
      paragraphs: [
        t("L’analyse automatique et la transcription fonctionnent sur un serveur distant. Leur état apparaît dans la barre haute, près du choix de la langue. S’ils sont injoignables, la recherche rapide, la lecture des pièces et le carnet restent disponibles."),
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
