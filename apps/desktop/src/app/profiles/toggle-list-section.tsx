import { useEffect, useRef, useState } from 'react'

import { PageLoader } from '@/components/page-loader'
import { Switch } from '@/components/ui/switch'
import { useI18n } from '@/i18n'
import { AlertTriangle } from '@/lib/icons'
import { notifyError } from '@/store/notifications'

import { PanelPill, PanelSectionLabel } from '../overlays/panel'

export interface ToggleItem {
  description?: string
  enabled: boolean
  label: string
  name: string
}

interface ToggleListSectionProps {
  /** Fetch the items for `profile`. Must target the profile explicitly. */
  load: (profile: string) => Promise<ToggleItem[]>
  /** Translated per-list copy — the caller owns the wording so the generic
   *  component never has to build sentences out of its own title. */
  loadFailedLabel: string
  loadingLabel: string
  /** Fired after a successful write. Teams membership drives what the team-lead
   *  picker can show, so that section has to reload when this list changes. */
  onChanged?: () => void
  profile: string
  /** Persist one toggle for `profile`. */
  toggle: (profile: string, name: string, enabled: boolean) => Promise<unknown>
  subtitle: string
  title: string
}

/** Enable/disable list scoped to one profile — shared by Tools and Skills,
 *  which differ only in which endpoints they call. Writes are optimistic and
 *  roll back on failure, so a rejected toggle doesn't leave the switch lying. */
export function ToggleListSection({
  load,
  loadFailedLabel,
  loadingLabel,
  onChanged,
  profile,
  subtitle,
  title,
  toggle
}: ToggleListSectionProps) {
  const { t } = useI18n()
  const [items, setItems] = useState<null | ToggleItem[]>(null)
  const [error, setError] = useState<null | string>(null)
  const [pending, setPending] = useState<Set<string>>(new Set())
  // Guards against a slow response for a previously selected profile landing
  // after the user has moved on and overwriting the new profile's list.
  const requested = useRef(profile)

  useEffect(() => {
    requested.current = profile
    setItems(null)
    setError(null)

    void (async () => {
      try {
        const loaded = await load(profile)

        if (requested.current === profile) {
          setItems(loaded)
        }
      } catch (err) {
        if (requested.current === profile) {
          setError(err instanceof Error ? err.message : loadFailedLabel)
        }
      }
    })()
  }, [load, loadFailedLabel, profile])

  async function handleToggle(item: ToggleItem, enabled: boolean) {
    setItems(current => current?.map(i => (i.name === item.name ? { ...i, enabled } : i)) ?? current)
    setPending(current => new Set(current).add(item.name))

    try {
      await toggle(profile, item.name, enabled)
      onChanged?.()
    } catch (err) {
      setItems(current => current?.map(i => (i.name === item.name ? { ...i, enabled: !enabled } : i)) ?? current)
      notifyError(err, t.profiles.failedToggle(item.label))
    } finally {
      setPending(current => {
        const next = new Set(current)

        next.delete(item.name)

        return next
      })
    }
  }

  const enabledCount = items?.filter(i => i.enabled).length ?? 0

  return (
    <section className="space-y-2">
      <div className="flex items-center gap-2">
        <PanelSectionLabel className="text-[0.7rem] tracking-[0.14em]">{title}</PanelSectionLabel>
        {items && <PanelPill tone="muted">{`${enabledCount}/${items.length}`}</PanelPill>}
      </div>
      <p className="text-xs text-muted-foreground">{subtitle}</p>

      {error ? (
        <div className="flex items-start gap-2 rounded bg-destructive/10 px-3 py-2 text-xs text-destructive">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      ) : !items ? (
        <PageLoader className="min-h-20" label={loadingLabel} />
      ) : items.length === 0 ? (
        <p className="text-xs text-muted-foreground/55">{t.profiles.noneAvailable}</p>
      ) : (
        <ul className="max-h-64 divide-y divide-foreground/5 overflow-auto rounded border border-foreground/10">
          {items.map(item => (
            <li className="flex items-center justify-between gap-3 px-2.5 py-1.5" key={item.name}>
              <div className="min-w-0">
                <p className="truncate text-xs text-foreground">{item.label}</p>
                {item.description && (
                  <p className="truncate text-[0.66rem] text-muted-foreground/70">{item.description}</p>
                )}
              </div>
              <Switch
                aria-label={item.label}
                checked={item.enabled}
                disabled={pending.has(item.name)}
                onCheckedChange={value => void handleToggle(item, value)}
                size="xs"
              />
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
