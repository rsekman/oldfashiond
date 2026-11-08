import subprocess
import sys
from datetime import datetime
from pathlib import Path
from tempfile import gettempdir

try:
    import humanfriendly

    def format_mtime(mtime):
        now = datetime.now()
        mtime = datetime.fromtimestamp(mtime)
        return humanfriendly.format_timespan(now - mtime) + " ago"

except ModuleNotFoundError:

    def format_mtime(mtime):
        # Format datetime according to current locale
        return datetime.fromtimestamp(mtime).strftime("%c%")


class Encoder:
    """
    The format-specific parts of the pipeline. Everything else (seeking,
    frame rate, user filters, scaling, subtitles) is common to all formats and
    built by main().
    """

    name = None

    def prepare(self, args, input_args, logger):
        """
        Run any passes needed before the final encode. input_args are the
        ffmpeg arguments up to and including the input file.
        """

    def input_args(self):
        """Returns ffmpeg arguments for additional inputs to the final encode."""
        return []

    def final_filter(self, link):
        """
        Returns the last filtergraph stage, reading from link. Its output must
        stay unlabeled for ffmpeg to automatically map it.
        """
        return f"{link} copy"

    def output_args(self):
        """Returns ffmpeg arguments specific to the output format."""
        return []


class GifEncoder(Encoder):
    name = "gif"

    def __init__(self, args):
        self.palette_path = (
            Path(gettempdir()) / Path(args.input).with_suffix(".palette.png").name
        )

    def prepare(self, args, input_args, logger):
        palette_path = self.palette_path
        if palette_path.exists() and not args.new_palette:
            mtime = format_mtime(palette_path.stat().st_mtime)
            logger(f"Reusing palette from {palette_path}, last modified {mtime}.")
            return

        palette_filters = args.palette_filters or args.filters
        palette_cmd = (
            ["ffmpeg"]
            + input_args
            + [
                "-lavfi",
                f"{palette_filters}, palettegen",
                "-update",
                "1",
                "-y",
                str(palette_path),
            ]
        )
        logger(f"Generating palette at {palette_path}")
        logger(subprocess.list2cmdline(palette_cmd))
        palette_gen_status = subprocess.call(palette_cmd)
        if not palette_gen_status:
            logger("Successfully generated palette.")
        else:
            sys.exit("Palette generation failed.")

    def input_args(self):
        return ["-i", str(self.palette_path)]

    def final_filter(self, link):
        return f"{link}[1:v] paletteuse"


class WebpEncoder(Encoder):
    name = "webp"

    def __init__(self, args):
        pass

    def output_args(self):
        # Unlike gif, the webp muxer does not loop forever by default
        return ["-c:v", "libwebp_anim", "-loop", "0"]


ENCODERS = {".gif": GifEncoder, ".webp": WebpEncoder}


def encoder_for(args):
    """
    Returns the Encoder for the file extension of args.output. Raises
    ValueError if the extension is not a supported format.
    """
    suffix = Path(args.output).suffix.lower()
    if suffix not in ENCODERS:
        supported = ", ".join(ENCODERS)
        raise ValueError(
            f"cannot determine format of {args.output}: expected one of {supported}"
        )
    return ENCODERS[suffix](args)
