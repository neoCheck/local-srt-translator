#!/usr/bin/env python3
import subprocess
import json
import httpx
import typer
from pathlib import Path
from datetime import datetime

app = typer.Typer()


def translate_text_libre(text: str) -> str:
    with httpx.Client(timeout=None) as client:
        response = client.post(
            url=f"http://localhost:5001/translate",
            json={
                "q": text,
                "source": "en",
                "target": "fr",
            }
        )
    if response.status_code != 200:
        return ""
    return response.json().get("translatedText") or ""


def translate_chunk(chunk: str) -> str:
    split_chunk = chunk.split('\n')
    header = split_chunk[:2]
    content = split_chunk[2:]
    content_str = "\n".join(content)

    # Determine if translation is needed
    if "♪" in content_str:
        translated_content = content_str
    elif content_str.startswith("<i>") and content_str.endswith("</i>"):
        content_str = content_str.replace("<i>", "").replace("</i>", "")
        translated = translate_text_libre(content_str)
        translated_content = f"<i>{translated}</i>"
    else:
        content_str = content_str.replace("<i>", "").replace("</i>", "")
        translated_content = translate_text_libre(content_str)

    # Reconstruct the translated chunk
    translated_chunk = "\n".join(header + [translated_content])
    print(header[0])
    return translated_chunk


def translate_srt(input_file: Path, output_file: Path) -> None:
    """
    Translate the content of an SRT file to a specified language.

    Args:
        input_file (Path): Path to the input SRT file.
        output_file (Path): Path to save the translated SRT file.
    """

    # Read the content of the input file
    with open(input_file, 'r', encoding='utf-8') as new_file:
        new_srt_content = new_file.read()

    data_list = [
        translate_chunk(chunk)
        for chunk in new_srt_content.split('\n\n')
    ]

    # Save the translated content to the output file
    with open(output_file, 'w', encoding='utf-8') as translated_file:
        translated_file.write("\n\n".join(data_list))
    typer.echo(f"Translation completed! Saved to {output_file}")


def extract_subtitle_index(input_file: Path) -> int:
    cmd = [
        "ffprobe",
        "-i", str(input_file),
        "-v", "quiet",
        "-print_format", "json",
        "-show_streams"
    ]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, text=True)
        ffprobe_info = json.loads(result.stdout)
    except subprocess.CalledProcessError as e:
        typer.echo(f"Error executing ffprobe: {e.stderr}")
        raise

    streams = ffprobe_info["streams"]
    subtitle_streams = [
        s for s in streams
        if s["codec_type"] == "subtitle" and s["disposition"]["forced"] == 0
    ]
    if not subtitle_streams:
        raise ValueError("Did not find subtitles in the input file")

    if len(subtitle_streams) == 1:
        return int(subtitle_streams[0]["index"])

    english_streams = [
        s for s in streams
        if s["codec_type"] == "subtitle" and s["disposition"]["forced"] == 0 and s["tags"]["language"] == "eng"
    ]
    if not english_streams:
        raise ValueError("Did not find English subtitle")
    return int(english_streams[0]["index"])


def extract_english_srt(input_file: Path, english_srt_file: Path) -> None:
    english_srt_index = extract_subtitle_index(input_file)

    cmd = [
        "ffmpeg",
        "-i", str(input_file),
        "-map", f"0:{english_srt_index}",
        str(english_srt_file),
    ]
    try:
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, text=True)
    except subprocess.CalledProcessError as e:
        typer.echo(f"Error executing ffmpeg: {e.stderr}")
        raise


def translate_input_file(input_file: Path) -> None:
    start = datetime.now()
    typer.echo(f"Started at {start}")
    typer.echo(f"Reading {input_file}")

    english_srt_file = input_file.with_suffix(".srt").with_stem(f"{input_file.stem}-en")
    french_srt_output_file = input_file.with_suffix(".srt").with_stem(f"{input_file.stem}-fr")

    extract_english_srt(input_file, english_srt_file)

    translate_srt(english_srt_file, french_srt_output_file)

    english_srt_file.unlink()

    end = datetime.now()
    duration = end - start
    typer.echo(f"Ended at {end}")
    typer.echo(f"Duration: {duration}")


@app.command()
def main(
    input_file_list: list[Path] = typer.Argument(..., help="Path to the input MKV file"),
) -> None:
    """
    Command-line tool to translate SRT files.
    """
    main_start = datetime.now()
    typer.echo(f"Started at {main_start}")

    for input_file in input_file_list:
        translate_input_file(input_file)

    main_end = datetime.now()
    main_duration = main_end - main_start
    typer.echo(f"Ended at {main_end}")
    typer.echo(f"Duration: {main_duration}")


if __name__ == "__main__":
    app()


# open /Applications/Docker.app
# docker start libretranslate
# ffprobe -i MKV_FILE -v quiet -print_format json -show_streams
# ffmpeg -i MKV_FILE -map 0:{index} SRT_OUTPUT_FILE
