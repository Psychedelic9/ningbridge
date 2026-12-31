import com.google.zxing.*;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;
import java.nio.file.*;
import javax.imageio.ImageIO;

class CheckPairingQR {
    public static void main(String[] args) throws Exception {
        var folder = Path.of("\u914d\u5bf9\u8d44\u6599");
        var img = ImageIO.read(folder.resolve("RustDesk\u670d\u52a1\u5668\u4e8c\u7ef4\u7801.png").toFile());
        var w = img.getWidth();
        var h = img.getHeight();
        var rgb = img.getRGB(0,0,w,h,null,0,w);
        var bitmap = new BinaryBitmap(new HybridBinarizer(new RGBLuminanceSource(w,h,rgb)));
        var value = new QRCodeReader().decode(bitmap).getText();
        var stored = Files.readString(folder.resolve("RustDesk\u5bfc\u5165.txt"));
        if (!value.equals("config="+stored)) throw new Exception("QR contents do not match local server import");
        System.out.println("PASS independent ZXing QR decode and exact matching");
    }
}
