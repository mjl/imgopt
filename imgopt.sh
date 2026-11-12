#!/bin/bash
# imgopt.sh — ImageOptim-style image optimizer using current tools (MacPorts).
# Run "imgopt.sh --help" for usage. Works with macOS's stock bash 3.2.
#
# Tools: PNG oxipng (+ pngquant lossy) · JPEG jpegtran/libjpeg-turbo (+ cjpegli
# if present, else jpegoptim, lossy) · GIF gifsicle · SVG svgo ·
# AVIF avifenc · WebP cwebp/gif2webp · JPEG XL cjxl.
# mozjpeg is not used: its MacPorts port is outdated and conflicts with
# libjpeg-turbo; jpegli left libjxl in 0.12 and has no port (build it yourself).

set -u
export PATH="/opt/local/bin:/opt/local/sbin:$PATH"

LOSSY=0; QUALITY=80; MAX=0; KEEP=0; JOBS=""; ALSO=""; DRY=0; INSTALL=0; BEST=""; REPLACE=0; MINSAVE=0; EXCLUDE=""

usage() {
  local b="" r="" me; me=$(basename "$0")
  [ -t 1 ] && b=$(tput bold 2>/dev/null) && r=$(tput sgr0 2>/dev/null)
  cat <<EOF
${b}imgopt${r} — optimize PNG, JPEG, GIF and SVG in place (lossless by default).
A file is only replaced if the result is smaller. Symlinks are not followed;
.git, node_modules and Trash folders are skipped.

${b}Usage:${r} $me [options] FILE|DIR ...

${b}Compression${r}
  -l, --lossy           allow lossy compression
  -q, --quality N       quality for lossy encodes, 0-100 (default 80)
  -m, --max             slowest/strongest settings
  -k, --keep-meta       keep EXIF etc. (default strips it but keeps colour
                        profiles; rotated JPEGs always keep it)

${b}Format conversion${r}
  -b, --best LIST       also try avif,webp,jxl (or "all"), keep the smallest;
                        the winner is written next to the original
  -x, --exclude LIST    leave formats out of --best (or: -b all,-jxl)
      --replace         with --best: move the original to the Trash
  -a, --also LIST       always write extra copies in these formats

${b}Control${r}
  -s, --min-saving PCT  leave files alone unless they shrink by >= PCT%
  -n, --dry-run         only report what would be saved
  -j, --jobs N          parallel jobs (default: CPU count)
      --install         install/upgrade all tools via MacPorts
  -h, --help            this help

${b}Examples${r}
  $me ~/Sites/img                   lossless, whole folder
  $me -n -l .                       preview lossy savings
  $me -l -q 75 -s 5 shots/          lossy, skip files saving < 5%
  $me -b all,-jxl photos/           lossless conversion, no JPEG XL
  $me -l -b all --replace photos/   smallest format wins, originals to Trash

Without -l, --best converts only losslessly (e.g. JPEG -> JXL, ~20% smaller).
With -l, quality scales differ per encoder; check results before --replace.
EOF
  exit "${1:-0}"
}
have() { command -v "$1" >/dev/null 2>&1; }

# shown when run without arguments
suggest() {
  local me; me=$(basename "$0")
  echo "imgopt — ImageOptim-style image optimizer. Suggested usage:"
  echo
  if ! have oxipng || ! have jpegtran || ! have gifsicle; then
    echo "  0. Install the tools first (MacPorts):"
    echo "       $me --install"
    echo
  fi
  cat <<EOF
  1. Preview what lossless optimization would save:
       $me -n ~/Pictures/web
  2. Optimize in place, only touching files that shrink by 3% or more:
       $me -s 3 ~/Pictures/web
  3. For web images, also find the smallest modern format (AVIF/WebP/JXL):
       $me -n -l -b all ~/Pictures/web
  4. Same, but leave out formats you don't want (here JPEG XL):
       $me -n -l -b all -x jxl ~/Pictures/web

  All options and more examples:  $me --help
EOF
  exit 1
}
size() { wc -c < "$1" | tr -d ' '; }
warn() { printf 'imgopt: %s\n' "$*" >&2; }
# enough BEFORE AFTER — true if AFTER is smaller by at least MINSAVE percent
enough() { awk -v b="$1" -v a="$2" -v m="$MINSAVE" 'BEGIN { exit !(a < b && (b - a) * 100 >= m * b) }'; }
pct() { awk -v b="$1" -v a="$2" 'BEGIN { printf "%.1f", (b - a) * 100 / b }'; }

# ---------------------------------------------------------------- install --
PORTS="oxipng pngquant jpegoptim libjpeg-turbo gifsicle libjxl libavif webp"
# binary:purpose (checked after install)
TOOLS="oxipng:PNG pngquant:PNG-lossy jpegtran:JPEG jpegoptim:JPEG-lossy-fallback
cjpegli:JPEG-lossy gifsicle:GIF svgo:SVG avifenc:AVIF cwebp:WebP gif2webp:GIF-to-WebP cjxl:JPEG-XL"

do_install() {
  if ! have port; then
    warn "MacPorts not found. Install it from https://www.macports.org/install.php first."
    return 1
  fi
  if port -q installed mozjpeg 2>/dev/null | grep -q active; then
    warn "mozjpeg is installed and conflicts with libjpeg-turbo (needed by libjxl)."
    warn "Remove it with: sudo port uninstall mozjpeg   then re-run --install."
    return 1
  fi
  # npm: use whatever npm is already there; otherwise the newest npmNN port
  local ports="$PORTS" npmport
  if have npm; then
    echo "==> npm already installed ($(command -v npm)), not installing an npm port"
  else
    npmport=$(port -q list 'npm[0-9]*' 2>/dev/null | awk '{print $1}' | sort -t m -k 2 -n | tail -1)
    [ -n "$npmport" ] && ports="$ports $npmport"
  fi
  echo "==> sudo port -N install $ports"
  # shellcheck disable=SC2086
  sudo port -N install $ports || { warn "port install failed"; return 1; }
  echo "==> upgrading outdated ports among them (if any)"
  # shellcheck disable=SC2086
  sudo port -N upgrade $ports 2>/dev/null
  hash -r
  echo "==> sudo npm install -g svgo"
  if have npm; then sudo npm install -g svgo || warn "svgo install failed (SVG will be skipped)"
  else warn "npm not found after install; SVG will be skipped"; fi
  hash -r

  echo; echo "==> tool check"
  local entry bin missing=0
  for entry in $TOOLS; do
    bin=${entry%%:*}
    if have "$bin"; then printf '  ok       %-10s %s\n' "$bin" "${entry#*:}"
    else printf '  MISSING  %-10s %s\n' "$bin" "${entry#*:}"; missing=1; fi
  done
  [ "$missing" = 1 ] && warn "some tools missing; matching formats/options will be skipped"
  return 0
}

# ------------------------------------------------------------- conversion --
# encode_to SRC SRCEXT FMT OUT — lossless unless LOSSY=1; returns 1 if the
# conversion isn't possible (e.g. JPEG -> AVIF without -l).
encode_to() {
  local src="$1" sext="$2" fmt="$3" out="$4" speed=6 effort=7
  [ "$MAX" = 1 ] && speed=3 && effort=9
  case "$fmt" in
    avif)
      have avifenc || return 1
      [ "$sext" = gif ] && return 1
      local meta=""; [ "$KEEP" = 0 ] && meta="--ignore-exif --ignore-xmp"
      if [ "$LOSSY" = 1 ]; then
        # shellcheck disable=SC2086
        avifenc -q "$QUALITY" -s "$speed" $meta "$src" "$out" >/dev/null 2>&1
      elif [ "$sext" = png ]; then
        # shellcheck disable=SC2086
        avifenc --lossless -s "$speed" $meta "$src" "$out" >/dev/null 2>&1
      else return 1; fi ;;
    webp)
      if [ "$sext" = gif ]; then
        have gif2webp || return 1
        if [ "$LOSSY" = 1 ]; then gif2webp -lossy -q "$QUALITY" -m 6 -mt -quiet "$src" -o "$out"
        else gif2webp -m 6 -mt -quiet "$src" -o "$out"; fi
      else
        have cwebp || return 1
        local meta="icc"; [ "$KEEP" = 1 ] && meta="all"
        if [ "$LOSSY" = 1 ]; then cwebp -q "$QUALITY" -m 6 -mt -metadata "$meta" -quiet "$src" -o "$out"
        elif [ "$sext" = png ]; then cwebp -lossless -z 9 -mt -metadata "$meta" -quiet "$src" -o "$out"
        else return 1; fi
      fi ;;
    jxl)
      have cjxl || return 1
      if [ "$sext" = jpg ] || [ "$sext" = jpeg ]; then
        if [ "$LOSSY" = 1 ]; then cjxl --lossless_jpeg=0 -q "$QUALITY" -e "$effort" "$src" "$out" >/dev/null 2>&1
        else cjxl --lossless_jpeg=1 -e "$effort" "$src" "$out" >/dev/null 2>&1; fi
      elif [ "$LOSSY" = 1 ]; then cjxl -q "$QUALITY" -e "$effort" "$src" "$out" >/dev/null 2>&1
      else cjxl -d 0 -e "$effort" "$src" "$out" >/dev/null 2>&1; fi ;;
    *) return 1 ;;
  esac
  [ -s "$out" ]
}

# move a file to the macOS Trash (recoverable)
trash_file() {
  if [ -x /usr/bin/trash ]; then /usr/bin/trash "$1" 2>/dev/null && return 0; fi   # macOS 15+
  local d="$HOME/.Trash" n; n=$(basename "$1")
  [ -d "$d" ] || { warn "no Trash folder, keeping $1"; return 1; }
  [ -e "$d/$n" ] && n="${n%.*} $(date +%H%M%S)-$$.${n##*.}"
  mv "$1" "$d/$n"
}

# place_new SRC TARGET — copy SRC to TARGET unless TARGET exists. The name is
# claimed atomically first, so parallel workers (photo.png and photo.jpg both
# -> photo.avif) can't overwrite each other. Returns 1 if TARGET exists, 2 on
# write errors.
place_new() {
  ( set -C; : > "$2" ) 2>/dev/null || { [ -e "$2" ] && return 1; return 2; }
  cp "$1" "$2.imgopt-tmp" 2>/dev/null && mv -f "$2.imgopt-tmp" "$2" && return 0
  rm -f "$2.imgopt-tmp" "$2"
  return 2
}

# jpeg_orientation FILE — print the EXIF orientation (1-8) of a JPEG, if any
jpeg_orientation() {
  od -An -v -tu1 -N 131072 "$1" 2>/dev/null | awk '
    function u16(o) { return le ? b[o] + b[o+1] * 256 : b[o] * 256 + b[o+1] }
    function u32(o) { return le ? u16(o) + u16(o+2) * 65536 : u16(o) * 65536 + u16(o+2) }
    { for (i = 1; i <= NF; i++) b[n++] = $i }
    END {
      if (b[0] != 255 || b[1] != 216) exit
      p = 2
      while (p + 10 < n && b[p] == 255) {
        m = b[p+1]
        if (m == 255) { p++; continue }          # fill byte
        if (m == 218 || m == 217) exit           # start of scan / end of image
        if (m == 225 && b[p+4] == 69 && b[p+5] == 120 && b[p+6] == 105 && b[p+7] == 102 && b[p+8] == 0) {
          t = p + 10; le = (b[t] == 73)          # "Exif\0\0", then TIFF header
          ifd = t + u32(t + 4); cnt = u16(ifd)
          for (i = 0; i < cnt && ifd + 14 + i * 12 <= n; i++)
            if (u16(ifd + 2 + i * 12) == 274) { print u16(ifd + 10 + i * 12); exit }
          exit
        }
        p += 2 + b[p+2] * 256 + b[p+3]
      }
    }'
}

# ---------------------------------------------------------------- one file --
# Runs in a worker process. Prints "RESULT<TAB>before<TAB>after<TAB>path".
optimize_one() {
  local f="$1" ext tmp best before after
  ext=$(printf '%s' "${f##*.}" | tr '[:upper:]' '[:lower:]')
  case "$ext" in png|jpg|jpeg|gif|svg) ;; *) return 0 ;; esac
  before=$(size "$f")
  [ "$before" -gt 0 ] || return 0
  # stripping EXIF from a rotated JPEG (phone photos) would show it sideways:
  # keep its metadata (here and in encode_to, via dynamic scope)
  local KEEP=$KEEP o
  if [ "$KEEP" = 0 ] && { [ "$ext" = jpg ] || [ "$ext" = jpeg ]; }; then
    o=$(jpeg_orientation "$f")
    [ -n "$o" ] && [ "$o" != 1 ] && KEEP=1
  fi
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/imgopt.XXXXXX") || return 1
  TMPD=$tmp   # removed by the worker's trap if interrupted
  best="$tmp/best.$ext"
  cp "$f" "$best"

  # keep candidate $1 if it is non-empty and smaller than the current best
  consider() { [ -s "$1" ] && [ "$(size "$1")" -lt "$(size "$best")" ] && mv -f "$1" "$best"; return 0; }

  case "$ext" in
    png)
      if [ "$LOSSY" = 1 ] && have pngquant; then
        local qmin=$((QUALITY - 20)); [ $qmin -lt 0 ] && qmin=0
        local strip=""; [ "$KEEP" = 0 ] && strip="--strip"
        pngquant --quality="$qmin-$QUALITY" --speed 1 $strip --skip-if-larger \
          --force --output "$tmp/q.png" -- "$best" 2>/dev/null && consider "$tmp/q.png"
      fi
      if have oxipng; then
        local oargs="-o 4"; [ "$MAX" = 1 ] && oargs="-o max --zopfli"
        local ostrip="--strip safe"; [ "$KEEP" = 1 ] && ostrip=""
        # shellcheck disable=SC2086
        oxipng $oargs $ostrip --alpha -q --out "$tmp/o.png" "$best" 2>/dev/null && consider "$tmp/o.png"
      fi
      ;;
    jpg|jpeg)
      local copy="icc"; [ "$KEEP" = 1 ] && copy="all"   # strip EXIF etc., keep colour profile
      if [ "$LOSSY" = 1 ]; then
        if have cjpegli && cjpegli "$best" "$tmp/l.jpg" -q "$QUALITY" >/dev/null 2>&1; then
          consider "$tmp/l.jpg"
        elif have jpegoptim; then
          local js="--strip-com --strip-exif --strip-iptc --strip-xmp"; [ "$KEEP" = 1 ] && js=""
          # shellcheck disable=SC2086
          jpegoptim -q --max="$QUALITY" $js --stdout "$best" > "$tmp/l.jpg" 2>/dev/null && consider "$tmp/l.jpg"
        fi
      fi
      if have jpegtran; then
        jpegtran -copy "$copy" -optimize -progressive -outfile "$tmp/p.jpg" "$best" 2>/dev/null && consider "$tmp/p.jpg"
        jpegtran -copy "$copy" -optimize -outfile "$tmp/b.jpg" "$best" 2>/dev/null && consider "$tmp/b.jpg"
      elif have jpegoptim; then
        local js="--strip-com --strip-exif --strip-iptc --strip-xmp"; [ "$KEEP" = 1 ] && js=""
        # shellcheck disable=SC2086
        jpegoptim -q $js --all-progressive --stdout "$best" > "$tmp/p.jpg" 2>/dev/null && consider "$tmp/p.jpg"
      fi
      ;;
    gif)
      if have gifsicle; then
        local gargs="-O3 --careful --no-warnings --same-delay --same-loopcount"
        [ "$KEEP" = 0 ] && gargs="$gargs --no-comments --no-names"
        [ "$LOSSY" = 1 ] && gargs="$gargs --lossy=$(( (100 - QUALITY) * 2 ))"
        # shellcheck disable=SC2086
        gifsicle $gargs -o "$tmp/g.gif" "$best" 2>/dev/null && consider "$tmp/g.gif"
      fi
      ;;
    svg)
      if have svgo; then
        svgo --multipass --quiet -i "$best" -o "$tmp/s.svg" >/dev/null 2>&1 && consider "$tmp/s.svg"
      fi
      ;;
  esac

  after=$(size "$best")

  # --best: try other formats (from the original file), remember the smallest
  local win="" winsize="$after" winext="" fmt cs target=""
  if [ -n "$BEST" ] && [ "$ext" != svg ]; then
    for fmt in $(printf '%s' "$BEST" | tr ',' ' '); do
      encode_to "$f" "$ext" "$fmt" "$tmp/c.$fmt" 2>/dev/null || continue
      cs=$(size "$tmp/c.$fmt")
      if [ "$cs" -lt "$winsize" ]; then win="$tmp/c.$fmt"; winsize=$cs; winext=$fmt; fi
    done
  fi
  if [ -n "$win" ]; then
    target="${f%.*}.$winext"
    if [ -e "$target" ]; then
      warn "$target exists, not overwriting (would be $winsize bytes)"
      win=""
    fi
  fi

  # apply the --min-saving threshold
  local note=""
  if [ -n "$win" ] && ! enough "$before" "$winsize"; then
    win=""
  fi
  if [ "$after" -lt "$before" ] && ! enough "$before" "$after"; then
    note="  (only $(pct "$before" "$after")% < ${MINSAVE}%, untouched)"
    after=$before
  fi
  # --replace: the original goes to the Trash as it was, not re-encoded
  [ -n "$win" ] && [ "$REPLACE" = 1 ] && after=$before

  if [ "$after" -lt "$before" ] && [ "$DRY" = 0 ]; then
    # overwrite in place (keeps permissions, xattrs, hard links); ignore Ctrl-C
    # meanwhile so the file is never left half-written
    trap '' INT TERM
    cat "$best" > "$f" || { warn "failed to write $f"; after=$before; }
    trap 'rm -rf "$TMPD"; exit 130' INT TERM
  fi

  if [ -n "$win" ] && [ "$DRY" = 0 ]; then
    place_new "$win" "$target"
    case $? in
      0) [ "$REPLACE" = 1 ] && trash_file "$f" ;;
      1) warn "$target exists, not overwriting (would be $winsize bytes)"; win="" ;;
      *) warn "failed to write $target"; win="" ;;
    esac
  fi

  if [ -n "$win" ]; then
    [ "$after" -lt "$before" ] && note="; original $(pct "$before" "$after")% smaller in place"
    printf 'RESULT\t%s\t%s\t%s  [%s -> %s: %s%s]\n' "$before" "$winsize" "$f" "$ext" "$winext" "${target##*/}" "$note"
  else
    printf 'RESULT\t%s\t%s\t%s%s\n' "$before" "$after" "$f" "$note"
  fi

  # --also: extra copies in other formats (lossless where possible, else lossy
  # at -q); existing files are never overwritten
  if [ -n "$ALSO" ] && [ "$DRY" = 0 ] && [ "$ext" != svg ] && [ -e "$f" ]; then
    for fmt in $(printf '%s' "$ALSO" | tr ',' ' '); do
      [ -e "${f%.*}.$fmt" ] && continue
      { encode_to "$f" "$ext" "$fmt" "$tmp/a.$fmt" ||
        LOSSY=1 encode_to "$f" "$ext" "$fmt" "$tmp/a.$fmt"; } 2>/dev/null \
        && place_new "$tmp/a.$fmt" "${f%.*}.$fmt"
    done
  fi
  rm -rf "$tmp"
}

# ------------------------------------------------------------ worker mode --
if [ "${1:-}" = "--_worker" ]; then
  LOSSY=$2 QUALITY=$3 MAX=$4 KEEP=$5 ALSO=$6 DRY=$7 BEST=$8 REPLACE=$9 MINSAVE=${10}; shift 10
  TMPD=""
  trap 'rm -rf "$TMPD"; exit 130' INT TERM
  for f in "$@"; do optimize_one "$f"; done
  exit 0
fi

# ------------------------------------------------------------------- main --
[ $# -eq 0 ] && suggest
paths=()
# options that take a value: fail cleanly if it's missing
needval() { [ $# -ge 2 ] && [ -n "$2" ] || { warn "$1 needs a value"; exit 1; }; }
while [ $# -gt 0 ]; do
  case "$1" in
    -q|--quality|-j|--jobs|-a|--also|-b|--best|-x|--exclude|-s|--min-saving) needval "$@" ;;
  esac
  case "$1" in
    -l|--lossy)     LOSSY=1 ;;
    -q|--quality)   QUALITY="$2"; shift ;;
    -m|--max)       MAX=1 ;;
    -k|--keep-meta) KEEP=1 ;;
    -j|--jobs)      JOBS="$2"; shift ;;
    -a|--also)      ALSO="$2"; shift ;;
    -n|--dry-run)   DRY=1 ;;
    -b|--best)      BEST="$2"; shift ;;
    --replace)      REPLACE=1 ;;
    -x|--exclude)   EXCLUDE="$EXCLUDE,$2"; shift ;;
    -s|--min-saving) MINSAVE="$2"; shift ;;
    --install)      INSTALL=1 ;;
    -h|--help)      usage 0 ;;
    --)             shift; paths+=("$@"); break ;;
    -*)             warn "unknown option $1"; usage 1 ;;
    *)              paths+=("$1") ;;
  esac
  shift
done
case "$QUALITY" in *[!0-9]*) warn "quality must be 0-100"; exit 1 ;; esac
[ "$QUALITY" -le 100 ] || { warn "quality must be 0-100"; exit 1; }
case "$MINSAVE" in *[!0-9.]*|*.*.*|.) warn "min-saving must be a percentage, 0-100"; exit 1 ;; esac
awk -v m="$MINSAVE" 'BEGIN { exit !(m <= 100) }' || { warn "min-saving must be 0-100"; exit 1; }
[ -z "$JOBS" ] && JOBS=$(sysctl -n hw.ncpu 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)
case "$JOBS" in *[!0-9]*|0) warn "jobs must be a positive number"; exit 1 ;; esac

if [ "$INSTALL" = 1 ]; then
  do_install || exit 1
  [ ${#paths[@]} -eq 0 ] && exit 0
  echo
fi
[ ${#paths[@]} -eq 0 ] && usage 1
# normalize --best: expand "all", drop "-fmt" entries and --exclude, dedupe
if [ -n "$BEST" ] || [ -n "$EXCLUDE" ]; then
  [ -z "$BEST" ] && BEST="all"   # -x alone implies --best all
  inc=""; exc=" "
  for t in $(printf '%s,%s' "$BEST" "$(printf '%s' "$EXCLUDE" | sed 's/\([^,][^,]*\)/-\1/g')" \
             | tr 'A-Z' 'a-z' | sed 's/jpegxl/jxl/g; s/jpeg-xl/jxl/g' | tr ',' ' '); do
    case "$t" in
      all)                 inc="$inc avif webp jxl" ;;
      avif|webp|jxl)       inc="$inc $t" ;;
      -avif|-webp|-jxl)    exc="$exc${t#-} " ;;
      *) warn "unknown format '$t' (use avif, webp, jxl, all)"; exit 1 ;;
    esac
  done
  BEST=""
  for t in $inc; do
    case "$exc" in *" $t "*) continue ;; esac
    case ",$BEST," in *",$t,"*) continue ;; esac
    BEST="${BEST:+$BEST,}$t"
  done
  [ -z "$BEST" ] && { warn "--best: nothing left after exclusions"; exit 1; }
fi
[ "$REPLACE" = 1 ] && [ -z "$BEST" ] && { warn "--replace needs --best"; exit 1; }
ALSO=$(printf '%s' "$ALSO" | tr 'A-Z' 'a-z' | sed 's/jpeg-*xl/jxl/g')
for t in $(printf '%s' "$ALSO" | tr ',' ' '); do
  case "$t" in avif|webp|jxl) ;; *) warn "unknown --also format '$t' (use avif, webp, jxl)"; exit 1 ;; esac
done

# absolute path to this script, for the worker processes
case "$0" in /*) SELF=$0 ;; *) SELF="$PWD/$0" ;; esac
# make paths safe for tools that would read "-foo.png" as an option
i=0
while [ $i -lt ${#paths[@]} ]; do
  case "${paths[$i]}" in /*|./*|../*) ;; *) paths[$i]="./${paths[$i]}" ;; esac
  i=$((i + 1))
done
for t in oxipng:PNG jpegtran:JPEG gifsicle:GIF svgo:SVG; do
  have "${t%%:*}" || warn "${t%%:*} not found, ${t#*:} files will be skipped (run: $(basename "$0") --install)"
done

# (symlinks are not followed; .git, node_modules and Trash folders are skipped)
find "${paths[@]}" \( -type d \( -name .git -o -name node_modules -o -name .Trash \) -prune \) -o \
    -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.gif' -o -iname '*.svg' \) \
    ! -name '*.imgopt-tmp' -print0 \
  | xargs -0 -n 4 -P "$JOBS" /bin/bash "$SELF" --_worker "$LOSSY" "$QUALITY" "$MAX" "$KEEP" "$ALSO" "$DRY" "$BEST" "$REPLACE" "$MINSAVE" \
  | awk -F '\t' '
      $1 == "RESULT" {
        b = $2; a = $3; p = $4
        n++; tb += b; ta += a
        sub(/^\.\//, "", p)
        if (a < b) printf "%6.1f%%  %8d -> %8d  %s\n", (b - a) * 100 / b, b, a, p
        else       printf "    --   %8d             %s\n", b, p
      }
      END {
        if (n) printf "\n%d files, %d -> %d bytes, saved %d bytes (%.1f%%)\n", n, tb, ta, tb - ta, (tb ? (tb - ta) * 100 / tb : 0)
        else print "no images found"
      }'
