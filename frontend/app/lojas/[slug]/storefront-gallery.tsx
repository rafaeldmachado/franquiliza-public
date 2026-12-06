"use client";

import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { ChevronLeft, ChevronRight, ImageOff, Play, Share2, ZoomIn, ZoomOut } from "lucide-react";
import { Button } from "@/components/arc/button/button";
import {
  Dialog,
  DialogContent,
  DialogTrigger,
} from "@/components/arc/dialog/dialog";
import { Input } from "@/components/arc/input/input";
import { photoKey } from "./storefront-preferences";
import s from "./storefront.module.css";

function aimZoom(surface: HTMLButtonElement, x: number, y: number) {
  const frame = surface.parentElement;
  if (!frame) return;
  const bounds = frame.getBoundingClientRect();
  const position = (offset: number, length: number) =>
    `${Math.max(0, Math.min(100, (offset / length) * 100))}%`;
  frame.style.setProperty("--zoom-x", position(x - bounds.left, bounds.width));
  frame.style.setProperty("--zoom-y", position(y - bounds.top, bounds.height));
}

function CardCover({
  photo, name, loaded, onLoad, onError,
}: {
  photo: string;
  name: string;
  loaded: boolean;
  onLoad: (photo: string) => void;
  onError: (photo: string) => void;
}) {
  const inspect = useCallback((image: HTMLImageElement | null) => {
    // The browser can finish a server-rendered image before hydration.
    if (!image?.complete || !image.currentSrc) return;
    if (image.naturalWidth) onLoad(photo);
    else onError(photo);
  }, [onLoad, onError, photo]);

  useEffect(() => {
    if (loaded) return;
    const timeout = window.setTimeout(() => onError(photo), 6_000);
    return () => window.clearTimeout(timeout);
  }, [loaded, onError, photo]);

  return (
    <img
      ref={inspect}
      className={s.galleryPhoto}
      src={photo}
      alt={name}
      loading="eager"
      referrerPolicy="no-referrer"
      draggable={false}
      onLoad={() => onLoad(photo)}
      onError={() => onError(photo)}
    />
  );
}

export function StorefrontGallery({
  name,
  images,
  onPhotoUnavailable,
  onCoverLoaded,
  coverLoaded = false,
  videos,
  editorial,
  style,
  details,
  onDetailChange,
  shareSku,
  shared,
  actions,
}: {
  name: string;
  images: string[];
  onPhotoUnavailable: (url: string) => void;
  onCoverLoaded?: (url: string) => void;
  coverLoaded?: boolean;
  videos: string[];
  editorial: boolean;
  style: CSSProperties;
  details: ReactNode;
  onDetailChange?: (open: boolean) => void;
  shareSku: (photo?: string) => string;
  shared?: { photo?: string; onClose: () => void };
  actions: ReactNode;
}) {
  const [selected, setSelected] = useState(shared?.photo);
  const [open, setOpen] = useState(Boolean(shared));
  const [shareNotice, setShareNotice] = useState("");
  const [shareLink, setShareLink] = useState("");
  const [zoomed, setZoomed] = useState(false);
  const touchStart = useRef<{ x: number; y: number } | null>(null);
  const touchMoved = useRef(false);
  const closeDetail = useRef<(() => void) | undefined>(undefined);
  const opener = useRef<HTMLButtonElement>(null);
  const [loadedPhoto, setLoadedPhoto] = useState<string>();
  const [failedDetailCover, setFailedDetailCover] = useState<string>();
  const cover = images[0];
  useEffect(() => () => closeDetail.current?.(), []);
  const detailImages = open && failedDetailCover ? images.filter((image) => image !== failedDetailCover) : images;
  const media = [...detailImages, ...videos];
  const index = Math.max(0, selected ? media.indexOf(selected) : 0);
  const current = media[index];
  async function share() {
    const url = new URL(window.location.pathname, window.location.origin);
    url.searchParams.set("produto", shareSku(current));
    try {
      if (current) url.searchParams.set("foto", await photoKey(current));
      if (navigator.share) {
        await navigator.share({ title: name, url: url.toString() });
      } else {
        await navigator.clipboard.writeText(url.toString());
        setShareNotice("Link copiado.");
      }
    } catch (error) {
      if (error instanceof Error && error.name === "AbortError") return;
      setShareLink(url.toString());
    }
  }
  const isVideo = index >= detailImages.length && Boolean(current);
  const hasPhoto = current && !isVideo;
  const resetZoom = useCallback(() => {
    setZoomed(false);
    touchStart.current = null;
    touchMoved.current = false;
  }, []);
  const photoFailed = useCallback(() => {
    if (!current) return;
    resetZoom();
    if (open && current === cover && coverLoaded) setFailedDetailCover(current);
    else onPhotoUnavailable(current);
  }, [cover, coverLoaded, current, onPhotoUnavailable, open, resetZoom]);
  const photoRef = useCallback((image: HTMLImageElement | null) => {
    // A failed server-rendered image can finish loading before hydration.
    if (!image?.complete || !image.currentSrc) return;
    if (image.naturalWidth) setLoadedPhoto(current);
    else photoFailed();
  }, [current, photoFailed]);
  const move = (step: number) => {
    resetZoom();
    setSelected(media[(index + step + media.length) % media.length]);
  };
  function renderMedia(expanded: boolean) {
    if (isVideo) {
      return expanded ? (
        <video
          key={current}
          className={s.galleryPhoto}
          src={current}
          poster={images[0]}
          controls
          playsInline
          preload="none"
          aria-label={`Vídeo de ${name}`}
        />
      ) : (
        <div className={s.missingImage} aria-hidden="true">
          <Play size={32} strokeWidth={1.25} />
        </div>
      );
    }
    return hasPhoto ? (
      <img
        key={current}
        ref={photoRef}
        className={expanded ? s.galleryPhoto : `${s.galleryPhoto} ${s.galleryPreview}`}
        data-loaded={loadedPhoto === current}
        src={current}
        alt={expanded ? name : ""}
        loading={expanded ? "eager" : "lazy"}
        referrerPolicy="no-referrer"
        draggable={false}
        onLoad={() => setLoadedPhoto(current)}
        onError={photoFailed}
      />
    ) : (
      <div className={s.missingImage}>
        <ImageOff size={24} strokeWidth={1.25} aria-hidden="true" />
        {expanded && <span className={s.srOnly} role="status">Imagem indisponível</span>}
      </div>
    );
  }
  const controls = media.length > 1 && (
    <>
      <Button
        className={s.galleryPrevious}
        variant="secondary"
        size="sm"
        aria-label={`${videos.length === 0 ? "Foto anterior" : "Item anterior"} de ${name}`}
        onClick={() => move(-1)}
      >
        <ChevronLeft size={16} aria-hidden="true" />
      </Button>
      <Button
        className={s.galleryNext}
        variant="secondary"
        size="sm"
        aria-label={`${videos.length === 0 ? "Próxima foto" : "Próximo item"} de ${name}`}
        onClick={() => move(1)}
      >
        <ChevronRight size={16} aria-hidden="true" />
      </Button>
      <span className={s.galleryCount} role="status">
        <span className={s.srOnly}>{isVideo ? "Vídeo " : "Foto "}</span>
        {index + 1} / {media.length}
      </span>
    </>
  );

  return (
    <Dialog open={open} onOpenChange={(open) => {
      setOpen(open);
      if (open) {
        onDetailChange?.(true);
        closeDetail.current = () => onDetailChange?.(false);
      } else {
        resetZoom();
        setFailedDetailCover(undefined);
        setShareNotice("");
        setShareLink("");
        shared?.onClose();
      }
    }}>
      {!shared && (
        <div className={s.galleryFrame}>
          {cover && onCoverLoaded ? (
            <CardCover key={cover} photo={cover} name={name} loaded={coverLoaded}
              onLoad={onCoverLoaded} onError={onPhotoUnavailable}
            />
          ) : renderMedia(false)}
          {cover && hasPhoto && current !== cover && renderMedia(false)}
          <DialogTrigger asChild>
            <Button
              ref={opener}
              className={s.galleryOpen}
              data-video={isVideo}
              variant="ghost"
              aria-label={isVideo ? `Reproduzir vídeo de ${name}` : current ? `Ampliar foto de ${name}` : `Ver detalhes de ${name}`}
            >
              {isVideo ? <Play size={16} aria-hidden="true" /> : <ZoomIn size={16} aria-hidden="true" />}
            </Button>
          </DialogTrigger>
          {controls}
        </div>
      )}
      <DialogContent
        className={s.photoDialog}
        title={name}
        aria-describedby={undefined}
        data-catalog-style={editorial ? "editorial" : "standard"}
        style={style}
        onCloseAutoFocus={(event) => {
          if (opener.current) {
            event.preventDefault();
            opener.current.focus({ preventScroll: true });
          }
          closeDetail.current?.();
          closeDetail.current = undefined;
        }}
        onKeyDown={(event) => {
          if (event.target instanceof HTMLVideoElement) return;
          if (media.length > 1 && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
            event.preventDefault();
            move(event.key === "ArrowLeft" ? -1 : 1);
          }
        }}
      >
        <div className={s.photoLayout}>
          <div className={s.expandedPhoto} data-zoomed={zoomed}>
            {renderMedia(true)}
            {hasPhoto && (
              <Button
                className={s.photoZoom}
                variant="ghost"
                aria-label="Ampliar foto"
                aria-pressed={zoomed}
                onClick={(event) => {
                  if (event.detail && touchMoved.current) return;
                  if (zoomed) {
                    resetZoom();
                    return;
                  }
                  const surface = event.currentTarget;
                  if (event.detail) {
                    aimZoom(surface, event.clientX, event.clientY);
                  } else {
                    surface.parentElement?.style.removeProperty("--zoom-x");
                    surface.parentElement?.style.removeProperty("--zoom-y");
                  }
                  setZoomed(true);
                }}
                onPointerDown={(event) => {
                  touchMoved.current = false;
                  touchStart.current = event.pointerType === "touch"
                    ? { x: event.clientX, y: event.clientY }
                    : null;
                }}
                onPointerMove={(event) => {
                  if (!zoomed) return;
                  const start = touchStart.current;
                  if (event.pointerType === "touch") {
                    if (!start) return;
                    if (!touchMoved.current) {
                      touchMoved.current = Math.hypot(event.clientX - start.x, event.clientY - start.y) > 8;
                      if (!touchMoved.current) return;
                    }
                  }
                  aimZoom(event.currentTarget, event.clientX, event.clientY);
                }}
                onPointerUp={() => { touchStart.current = null; }}
                onPointerCancel={() => { touchStart.current = null; }}
              >
                {zoomed ? (
                  <ZoomOut size={18} aria-hidden="true" />
                ) : (
                  <ZoomIn size={18} aria-hidden="true" />
                )}
              </Button>
            )}
            {controls}
          </div>
          <div className={s.photoDetails}>
            {details}
            <div className={s.customerActions}>
              {actions}
              <Button variant="secondary" onClick={share}>
                <Share2 size={16} aria-hidden="true" /> Compartilhar
              </Button>
            </div>
            {shareNotice && <p role="status">{shareNotice}</p>}
            {shareLink && <Input label="Link da peça" readOnly value={shareLink} onFocus={(event) => event.currentTarget.select()} />}
          </div>
        </div>
    </DialogContent>
    </Dialog>
  );
}
