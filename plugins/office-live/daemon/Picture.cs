using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;

namespace OfficeLive
{
    // A handler returns this instead of a JSON value to answer with image bytes.
    sealed class Picture
    {
        const int MaxHeight = 8000;

        public readonly byte[] Png;
        static string scratch;

        Picture(byte[] png)
        {
            Png = png;
        }

        // Empties the scratch directory: a daemon that was killed mid-export leaves its file behind.
        public static void Init(string baseDir)
        {
            scratch = Path.Combine(baseDir, "tmp");
            if (Directory.Exists(scratch)) Directory.Delete(scratch, true);
            Directory.CreateDirectory(scratch);
        }

        // Excel and PowerPoint export to a path only. The file lives for the duration of the call.
        public static Picture Exported(Action<string> export)
        {
            string path = Path.Combine(scratch, Guid.NewGuid().ToString("N") + ".png");
            try
            {
                export(path);
                return new Picture(File.ReadAllBytes(path));
            }
            finally
            {
                File.Delete(path);
            }
        }

        public static Picture FromMetafile(byte[] emf, int width)
        {
            using (MemoryStream source = new MemoryStream(emf))
            using (Metafile metafile = new Metafile(source))
            {
                int height = (int)Math.Max(1, (long)metafile.Height * width / metafile.Width);
                if (height > MaxHeight)
                {
                    width = (int)Math.Max(1, (long)width * MaxHeight / height);
                    height = MaxHeight;
                }
                using (Bitmap bitmap = new Bitmap(width, height))
                using (MemoryStream png = new MemoryStream())
                {
                    using (Graphics g = Graphics.FromImage(bitmap))
                    {
                        g.Clear(Color.White);
                        g.DrawImage(metafile, 0, 0, width, height);
                    }
                    bitmap.Save(png, ImageFormat.Png);
                    return new Picture(png.ToArray());
                }
            }
        }
    }
}
