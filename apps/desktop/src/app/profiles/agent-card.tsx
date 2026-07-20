import { useStore } from '@nanostores/react'
import { useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { deleteProfileAvatar, setProfileAvatar, updateProfileDisplayName } from '@/hermes'
import { useI18n } from '@/i18n'
import { readDesktopFileDataUrl } from '@/lib/desktop-fs'
import { profileColorSoft, resolveProfileColor } from '@/lib/profile-color'
import { profileInitial, profileLabel } from '@/lib/profile-label'
import { cn } from '@/lib/utils'
import { notify, notifyError } from '@/store/notifications'
import { $profileColors } from '@/store/profile'
import type { ProfileInfo } from '@/types/hermes'

// The avatar is stored extensionless at <profile>/avatar, so it reads through
// the same authenticated FS bridge the app already uses for gateway-local
// media — no image endpoint or blob plumbing of its own.
// The default profile has no identity color; mirror ProfileGlyph's fallback
// so its card still reads as a tinted disc rather than a bare square.
const FALLBACK_TINT = 'var(--ui-text-quaternary)'

function avatarFilePath(profile: ProfileInfo): string {
  return `${profile.path}/avatar`
}

/** Loads a profile's avatar as a data URL. `cacheBust` forces a re-read after
 *  an upload — the path never changes, so nothing else would invalidate it. */
function useAvatar(profile: ProfileInfo, cacheBust: number): null | string {
  const [dataUrl, setDataUrl] = useState<null | string>(null)
  const wanted = useRef(profile.name)

  useEffect(() => {
    wanted.current = profile.name
    setDataUrl(null)

    if (!profile.has_avatar) {
      return
    }
    void (async () => {
      try {
        const url = await readDesktopFileDataUrl(avatarFilePath(profile))

        // A slow read for a profile we've since navigated away from must not
        // paint the wrong face onto the current card.
        if (wanted.current === profile.name) {
          setDataUrl(url || null)
        }
      } catch {
        // A missing/unreadable avatar is not an error worth interrupting for
        // — the card falls back to the initial.
      }
    })()
  }, [cacheBust, profile])

  return dataUrl
}

interface AgentCardProps {
  onSelect: () => void
  profile: ProfileInfo
  selected: boolean
}

/** Square agent card: face, name, role. The grid's unit. */
export function AgentCard({ onSelect, profile, selected }: AgentCardProps) {
  const { t } = useI18n()
  const avatar = useAvatar(profile, 0)
  const colors = useStore($profileColors)
  const color = resolveProfileColor(profile.name, colors)
  const label = profileLabel(profile)

  return (
    <button
      className={cn(
        'group flex aspect-square w-full flex-col items-center justify-center gap-2 rounded-lg border p-3 text-center transition-colors',
        selected
          ? 'border-primary/60 bg-primary/5'
          : 'border-foreground/10 hover:border-foreground/25 hover:bg-foreground/[0.03]'
      )}
      onClick={onSelect}
      type="button"
    >
      <span
        className="grid size-14 shrink-0 place-items-center overflow-hidden rounded-full text-lg font-semibold uppercase"
        style={{ backgroundColor: profileColorSoft(color ?? FALLBACK_TINT, 22), color: color ?? undefined }}
      >
        {avatar ? (
          <img alt="" className="size-full object-cover" src={avatar} />
        ) : (
          profileInitial(label)
        )}
      </span>

      <span className="w-full min-w-0">
        <span className="block truncate text-xs font-medium text-foreground">{label}</span>
        {profile.description ? (
          <span className="mt-0.5 line-clamp-2 block text-[0.62rem] leading-tight text-muted-foreground/70">
            {profile.description}
          </span>
        ) : (
          <span className="mt-0.5 block text-[0.62rem] text-muted-foreground/45">{t.profiles.noRole}</span>
        )}
      </span>
    </button>
  )
}

/** Name + avatar editor for the detail pane. Both fields ship with the profile
 *  on `hermes profile export` / distribution install. */
export function AppearanceSection({ onSaved, profile }: { onSaved: () => void; profile: ProfileInfo }) {
  const { t } = useI18n()
  const p = t.profiles
  const saved = profile.display_name ?? ''
  const [name, setName] = useState(saved)
  const [busy, setBusy] = useState(false)
  const [cacheBust, setCacheBust] = useState(0)
  const fileRef = useRef<HTMLInputElement>(null)
  const avatar = useAvatar(profile, cacheBust)
  const colors = useStore($profileColors)
  const color = resolveProfileColor(profile.name, colors)

  useEffect(() => {
    setName(saved)
  }, [profile.name, saved])

  async function run(action: () => Promise<unknown>, success: string) {
    setBusy(true)

    try {
      await action()
      notify({ kind: 'success', title: success, message: profile.name })
      setCacheBust(value => value + 1)
      onSaved()
    } catch (err) {
      notifyError(err, p.failedUpdateProfile)
    } finally {
      setBusy(false)
    }
  }

  function handlePick(file: File | undefined) {
    if (!file) {
      return
    }

    void run(
      async () =>
        setProfileAvatar(profile.name, {
          bytes: await file.arrayBuffer(),
          contentType: file.type,
          filename: file.name
        }),
      p.avatarUpdated
    )
  }

  return (
    <section className="flex items-start gap-3">
      <button
        aria-label={p.changeAvatar}
        className="grid size-16 shrink-0 place-items-center overflow-hidden rounded-full text-xl font-semibold uppercase transition-opacity hover:opacity-80"
        disabled={busy}
        onClick={() => fileRef.current?.click()}
        style={{ backgroundColor: profileColorSoft(color ?? FALLBACK_TINT, 22), color: color ?? undefined }}
        type="button"
      >
        {avatar ? <img alt="" className="size-full object-cover" src={avatar} /> : profileInitial(profileLabel(profile))}
      </button>

      <input
        accept="image/png,image/jpeg,image/gif,image/webp"
        className="hidden"
        onChange={event => {
          handlePick(event.target.files?.[0])
          // Reset so re-picking the same file fires change again.
          event.target.value = ''
        }}
        ref={fileRef}
        type="file"
      />

      <div className="min-w-0 flex-1 space-y-2">
        <input
          className="w-full rounded border border-foreground/15 bg-transparent px-2 py-1 text-sm outline-none focus-visible:border-primary/60"
          disabled={busy}
          maxLength={120}
          onBlur={() => name !== saved && void run(() => updateProfileDisplayName(profile.name, name), p.nameSaved)}
          onChange={event => setName(event.target.value)}
          placeholder={profile.name}
          value={name}
        />
        <p className="text-[0.66rem] text-muted-foreground/70">{p.appearanceDesc}</p>
        {profile.has_avatar && (
          <Button
            disabled={busy}
            onClick={() => void run(() => deleteProfileAvatar(profile.name), p.avatarRemoved)}
            size="sm"
            variant="ghost"
          >
            {p.removePicture}
          </Button>
        )}
      </div>
    </section>
  )
}
