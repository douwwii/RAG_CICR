import type { KeyboardEvent } from "react";
import { useLanguage } from "../i18n";
import { kindLabel, roleLabel, statusLabel } from "../lib/workspace";
import type {
  EntityKind,
  EntityRole,
  WorkspaceEntity,
  WorkspaceRelation,
  WorkspaceStatus,
} from "../types";

export type GraphSelection = { type: "entity" | "relation"; id: string } | null;

const WIDTH = 640;
const HEIGHT = 420;
const NODE = 17;
const LABEL_LENGTH = 22;

// Le statut passe par le trait (plein, tirets, pointillés) et non par la seule couleur.
// Les couleurs viennent de la feuille de styles (classes `graph-status-*`), pas d’attributs.
const strokes: Record<WorkspaceStatus, { dash?: string; width: number }> = {
  confirmed: { width: 2.2 },
  to_check: { dash: "7 5", width: 1.8 },
  contradicted: { width: 2.2 },
  dismissed: { dash: "2 5", width: 1.6 },
};

const short = (text: string) =>
  text.length > LABEL_LENGTH ? text.slice(0, LABEL_LENGTH - 1) + "…" : text;

function Shape({
  kind,
  size,
  className,
}: {
  kind: EntityKind;
  size: number;
  className: string;
}) {
  if (kind === "place") {
    return (
      <rect
        className={className}
        x={-size}
        y={-size}
        width={size * 2}
        height={size * 2}
        rx={2}
      />
    );
  }
  if (kind === "organization") {
    const d = size * 1.3;
    return (
      <polygon className={className} points={`0,${-d} ${d},0 0,${d} ${-d},0`} />
    );
  }
  return (
    <circle
      className={className}
      r={size}
      strokeDasharray={kind === "other" ? "4 3" : undefined}
    />
  );
}

function activate(action: () => void) {
  return (event: KeyboardEvent) => {
    if (event.key === "Enter") {
      event.preventDefault();
      action();
    }
  };
}

export function RelationGraph({
  entities,
  relations,
  selected,
  onSelect,
}: {
  entities: WorkspaceEntity[];
  relations: WorkspaceRelation[];
  selected: GraphSelection;
  onSelect: (selection: GraphSelection) => void;
}) {
  const { t } = useLanguage();
  if (entities.length < 2) {
    return (
      <p className="people-empty">
        {t(
          "Ajoutez au moins deux protagonistes pour afficher le graphe des relations.",
        )}
      </p>
    );
  }

  const radius = Math.min(WIDTH, HEIGHT) / 2 - 62;
  const position = new Map(
    entities.map((entity, index) => {
      const angle = (2 * Math.PI * index) / entities.length - Math.PI / 2;
      return [
        entity.entity_id,
        {
          x: WIDTH / 2 + radius * Math.cos(angle),
          y: HEIGHT / 2 + radius * Math.sin(angle),
        },
      ];
    }),
  );
  const names = new Map(
    entities.map((entity) => [entity.entity_id, entity.name]),
  );
  // Le rôle colore le nœud ; il figure aussi dans son libellé accessible.
  const usedRoles = [
    ...new Set(entities.map((entity) => entity.role).filter(Boolean)),
  ] as EntityRole[];

  // Relations regroupées par paire de nœuds, pour empiler leurs libellés.
  const groups = new Map<string, WorkspaceRelation[]>();
  for (const relation of relations) {
    const key = [relation.source_entity, relation.target_entity]
      .sort()
      .join("|");
    groups.set(key, [...(groups.get(key) ?? []), relation]);
  }

  const edges = [...groups.values()].flatMap((group) =>
    group.map((relation, index) => {
      const from = position.get(relation.source_entity);
      const to = position.get(relation.target_entity);
      if (!from || !to) return null;
      const dx = to.x - from.x;
      const dy = to.y - from.y;
      const length = Math.hypot(dx, dy) || 1;
      // Décalage perpendiculaire, orienté de façon identique pour les deux sens de la paire.
      const sign = relation.source_entity < relation.target_entity ? 1 : -1;
      const shift = (index - (group.length - 1) / 2) * 8 * sign;
      const nx = (-dy / length) * shift;
      const ny = (dx / length) * shift;
      const ux = dx / length;
      const uy = dy / length;
      const line = {
        x1: from.x + nx + ux * (NODE + 3),
        y1: from.y + ny + uy * (NODE + 3),
        x2: to.x + nx - ux * (NODE + 5),
        y2: to.y + ny - uy * (NODE + 5),
      };
      const labelY =
        (from.y + to.y) / 2 + (index - (group.length - 1) / 2) * 15;
      return { relation, line, labelX: (from.x + to.x) / 2, labelY };
    }),
  );

  return (
    <figure className="workspace-graph">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="group"
        aria-label={t("Graphe des relations")}
      >
        <defs>
          {(Object.keys(strokes) as WorkspaceStatus[]).map((status) => (
            <marker
              key={status}
              id={`workspace-arrow-${status}`}
              viewBox="0 0 10 10"
              refX="9"
              refY="5"
              markerWidth="7"
              markerHeight="7"
              orient="auto-start-reverse"
            >
              <path
                d="M0,0 L10,5 L0,10 z"
                className={`graph-arrow graph-status-${status}`}
              />
            </marker>
          ))}
        </defs>
        {edges.map((edge) => {
          if (!edge) return null;
          const { relation, line, labelX, labelY } = edge;
          const style = strokes[relation.status];
          const isSelected =
            selected?.type === "relation" &&
            selected.id === relation.relation_id;
          const description = `${names.get(relation.source_entity)} → ${relation.label} → ${names.get(relation.target_entity)} (${t(statusLabel[relation.status])})`;
          const select = () =>
            onSelect({ type: "relation", id: relation.relation_id });
          return (
            <g
              key={relation.relation_id}
              className={`workspace-edge${isSelected ? " selected" : ""}`}
              tabIndex={0}
              role="button"
              aria-label={description}
              aria-pressed={isSelected}
              onClick={select}
              onKeyDown={activate(select)}
            >
              <title>{description}</title>
              <line {...line} className="graph-edge-hit" strokeWidth={14} />
              <line
                {...line}
                className={`graph-edge-line graph-status-${relation.status}`}
                strokeWidth={isSelected ? style.width + 1.4 : style.width}
                strokeDasharray={style.dash}
                markerEnd={`url(#workspace-arrow-${relation.status})`}
              />
              <text
                x={labelX}
                y={labelY}
                textAnchor="middle"
                dominantBaseline="middle"
                className="workspace-edge-label"
              >
                {short(relation.label)}
              </text>
            </g>
          );
        })}
        {entities.map((entity) => {
          const point = position.get(entity.entity_id)!;
          const isSelected =
            selected?.type === "entity" && selected.id === entity.entity_id;
          const description = `${entity.name} (${t(kindLabel[entity.kind])}${entity.role ? `, ${t(roleLabel[entity.role])}` : ""})`;
          const select = () =>
            onSelect({ type: "entity", id: entity.entity_id });
          return (
            <g
              key={entity.entity_id}
              transform={`translate(${point.x} ${point.y})`}
              className={`workspace-node${isSelected ? " selected" : ""}`}
              data-role={entity.role || undefined}
              tabIndex={0}
              role="button"
              aria-label={description}
              aria-pressed={isSelected}
              onClick={select}
              onKeyDown={activate(select)}
            >
              <title>{description}</title>
              <Shape
                kind={entity.kind}
                size={NODE}
                className="workspace-node-shape"
              />
              <text
                y={NODE + 16}
                textAnchor="middle"
                className="workspace-node-label"
              >
                {short(entity.name)}
              </text>
            </g>
          );
        })}
      </svg>
      <figcaption className="workspace-legend">
        <ul aria-label={t("Légende : forme des nœuds")}>
          {(["person", "place", "organization", "other"] as EntityKind[]).map(
            (kind) => (
              <li key={kind}>
                <svg
                  viewBox="-22 -22 44 44"
                  width="22"
                  height="22"
                  aria-hidden="true"
                >
                  <Shape
                    kind={kind}
                    size={12}
                    className="workspace-node-shape"
                  />
                </svg>
                {t(kindLabel[kind])}
              </li>
            ),
          )}
        </ul>
        {usedRoles.length > 0 && (
          <ul aria-label={t("Légende : couleur des rôles")}>
            {usedRoles.map((role) => (
              <li key={role}>
                <svg
                  viewBox="-22 -22 44 44"
                  width="22"
                  height="22"
                  aria-hidden="true"
                  className="workspace-node"
                  data-role={role}
                >
                  <circle className="workspace-node-shape" r={12} />
                </svg>
                {t(roleLabel[role])}
              </li>
            ))}
          </ul>
        )}
        <ul aria-label={t("Légende : trait des relations")}>
          {(Object.keys(strokes) as WorkspaceStatus[]).map((status) => (
            <li key={status}>
              <svg viewBox="0 0 40 8" width="40" height="8" aria-hidden="true">
                <line
                  x1="1"
                  y1="4"
                  x2="39"
                  y2="4"
                  className={`graph-edge-line graph-status-${status}`}
                  strokeWidth={strokes[status].width}
                  strokeDasharray={strokes[status].dash}
                />
              </svg>
              {t(statusLabel[status])}
            </li>
          ))}
        </ul>
      </figcaption>
    </figure>
  );
}
