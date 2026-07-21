import { useEffect, useRef, useState } from 'react'

import { PageLoader } from '@/components/page-loader'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { getProfileModelOptions, updateProfileModel } from '@/hermes'
import { useI18n } from '@/i18n'
import { AlertTriangle } from '@/lib/icons'
import { notify, notifyError } from '@/store/notifications'
import type { ModelOptionProvider, ProfileInfo } from '@/types/hermes'

import { PanelSectionLabel } from '../overlays/panel'

// One option value carries both halves — the backend writes model.default and
// model.provider together, and the same model id can exist under more than one
// provider, so a bare model string would be ambiguous.
const SEP = '␟'

function optionValue(provider: string, model: string): string {
  return `${provider}${SEP}${model}`
}

/** Model picker scoped to one profile. Options come from that profile's own
 *  provider credentials, so it can't be pointed at a model it cannot reach. */
export function ModelSection({ onSaved, profile }: { onSaved: () => void; profile: ProfileInfo }) {
  const { t } = useI18n()
  const p = t.profiles
  const [providers, setProviders] = useState<null | ModelOptionProvider[]>(null)
  const [error, setError] = useState<null | string>(null)
  const [saving, setSaving] = useState(false)
  const requested = useRef(profile.name)

  useEffect(() => {
    requested.current = profile.name
    setProviders(null)
    setError(null)

    void (async () => {
      try {
        const result = await getProfileModelOptions(profile.name)

        if (requested.current === profile.name) {
          setProviders(result.providers ?? [])
        }
      } catch (err) {
        if (requested.current === profile.name) {
          setError(err instanceof Error ? err.message : p.failedLoadModels)
        }
      }
    })()
  }, [p, profile.name])

  async function handleChange(value: string) {
    const [provider, model] = value.split(SEP)

    if (!provider || !model) {
      return
    }

    setSaving(true)

    try {
      await updateProfileModel(profile.name, provider, model)
      notify({ kind: 'success', title: p.modelSaved, message: `${model} · ${provider}` })
      onSaved()
    } catch (err) {
      notifyError(err, p.failedSaveModel)
    } finally {
      setSaving(false)
    }
  }

  const current = profile.provider && profile.model ? optionValue(profile.provider, profile.model) : undefined

  // A profile can sit on a model whose provider lost its credentials. Keep it
  // visible as the current value rather than showing an empty picker that
  // implies nothing is set.
  const currentMissing =
    current !== undefined &&
    providers !== null &&
    !providers.some(entry => (entry.models ?? []).some(m => optionValue(entry.slug, m) === current))

  return (
    <section className="space-y-2">
      <PanelSectionLabel className="text-[0.7rem] tracking-[0.14em]">{p.modelTitle}</PanelSectionLabel>
      <p className="text-xs text-muted-foreground">{p.modelDesc}</p>

      {error ? (
        <div className="flex items-start gap-2 rounded bg-destructive/10 px-3 py-2 text-xs text-destructive">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      ) : !providers ? (
        <PageLoader className="min-h-12" label={p.modelLoading} />
      ) : (
        <Select disabled={saving} onValueChange={value => void handleChange(value)} value={current}>
          <SelectTrigger className="h-8 rounded text-xs">
            <SelectValue placeholder={p.notSet} />
          </SelectTrigger>
          <SelectContent>
            {currentMissing && current && profile.model && (
              <SelectItem value={current}>{`${profile.model} · ${profile.provider} (${p.modelUnavailable})`}</SelectItem>
            )}
            {providers.map(entry =>
              (entry.models ?? []).map(model => (
                <SelectItem key={optionValue(entry.slug, model)} value={optionValue(entry.slug, model)}>
                  {model}
                  <span className="text-muted-foreground/55">{` · ${entry.name}`}</span>
                </SelectItem>
              ))
            )}
          </SelectContent>
        </Select>
      )}
    </section>
  )
}
