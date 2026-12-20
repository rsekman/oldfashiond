import logging
import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import gettempdir


def format_mtime(mtime):
    dt = datetime.fromtimestamp(mtime)
    try:
        from humanize import naturaltime

        return naturaltime(dt)
    except ModuleNotFoundError:
        # Format datetime according to current locale
        return dt.strftime("%c%")


logger = logging.getLogger(__name__)

SUB_OUT = "[sub_out]"


def call_ffmpeg(cmd, check=True):
    """
    Logs and runs the ffmpeg command cmd. Returns its exit status, or if
    check is set, raises subprocess.CalledProcessError if it is
    nonzero.
    """
    logger.debug(subprocess.list2cmdline(cmd))
    return subprocess.run(cmd, check=check).returncode


class Encoder:
    """
    The format-specific parts of the pipeline. Everything else (seeking,
    frame rate, user filters, scaling, subtitles) is common to all formats and
    built by main().
    """

    name = None

    def __init__(self, args):
        self.args = args

    def run(self, input_args, output_args, filters):
        """
        Runs the encode. input_args are the ffmpeg arguments up to and
        including the input file, output_args the common output arguments, and
        filters the common filtergraph stages, the last of which should output
        to SUB_OUT. Raises subprocess.CalledProcessError if ffmpeg fails.
        """
        self.prepare(input_args)

        logger.info(f"Encoding {self.name} to {self.args.output}")
        encode_cmd = (
            ["ffmpeg"]
            + input_args
            + self.input_args()
            + output_args
            + ["-lavfi", "; ".join(filters + [self.final_filter()])]
            + self.output_args()
            + ["-y", self.args.output]
        )
        call_ffmpeg(encode_cmd)

    def prepare(self, input_args):
        """
        Run any passes needed before the final encode. input_args are the
        ffmpeg arguments up to and including the input file.
        """

    def input_args(self):
        """Returns ffmpeg arguments for additional inputs to the final encode."""
        return []

    def final_filter(self):
        """
        Returns the last filtergraph stage, reading from SUB_OUT. Its output
        must stay unlabeled for ffmpeg to automatically map it.
        """
        return f"{SUB_OUT} copy"

    def output_args(self):
        """Returns ffmpeg arguments specific to the output format."""
        return []


class GifEncoder(Encoder):
    name = "gif"

    def __init__(self, args):
        super().__init__(args)
        if args.quality is not None:
            logger.warning("--quality has no effect on gif output.")
        self.palette_path = (
            Path(gettempdir()) / Path(args.input).with_suffix(".palette.png").name
        )

    def prepare(self, input_args):
        args = self.args
        palette_path = self.palette_path
        if palette_path.exists() and not args.new_palette:
            mtime = format_mtime(palette_path.stat().st_mtime)
            logger.info(f"Reusing palette from {palette_path}, last modified {mtime}.")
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
        logger.info(f"Generating palette at {palette_path}")
        call_ffmpeg(palette_cmd)
        logger.info("Successfully generated palette.")

    def input_args(self):
        return ["-i", str(self.palette_path)]

    def final_filter(self):
        return f"{SUB_OUT}[1:v] paletteuse"


class WebpEncoder(Encoder):
    name = "webp"

    def __init__(self, args):
        super().__init__(args)
        if args.palette_filters or args.new_palette:
            logger.warning(
                "--palette-filters and --new-palette have no effect on webp output."
            )

    def output_args(self):
        # Unlike gif, the webp muxer does not loop forever by default
        output_args = ["-c:v", "libwebp_anim", "-loop", "0"]
        if self.args.quality is not None:
            output_args += ["-quality", str(self.args.quality)]
        return output_args


ENCODERS = {".gif": GifEncoder, ".webp": WebpEncoder}


def encoder_for(output):
    """
    Returns the Encoder class for the file extension of output. Raises
    ValueError if the extension is not a supported format.
    """
    suffix = Path(output).suffix.lower()
    if suffix not in ENCODERS:
        supported = ", ".join(ENCODERS)
        raise ValueError(
            f"cannot determine format of {output}: expected one of {supported}"
        )
    return ENCODERS[suffix]
